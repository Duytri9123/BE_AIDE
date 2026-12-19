"""Run from BE_AIDE with python -m unittest scripts.verify_cabinet_takeoff -v."""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.endpoints.el_agent import next_action
from app.core.exceptions import AIVisionError
from app.models import AnalysisIteration, Base, Project, User
from app.schemas.ai import ChatRequest
from app.services.ai.assembly_accessory_selection import materialize_selected_accessories
from app.services.ai.cabinet_proposal import cabinet_proposal, physical_rows, requests_cabinet_bom, simple_pump_proposal
from app.services.ai.motor_starter_context import enrich_motor_starters
from app.services.ai.metering_pilot_lights import split_and_normalize_metering_pilot_lights
from app.services.ai.procurement_review import build_quotation_rows
from app.services.ai.regional_takeoff import extract_regions
from app.services.ai.scoped_takeoff import normalize_scoped_row
from app.services.ai.takeoff_pricebook import match_device, published_rows
from app.services.ingestion.drawing_perspective import find_drawing_quad, rectify_drawing_crop


class Requirements(unittest.IsolatedAsyncioTestCase):
    async def test_review_reopens_selected_takeoff_without_ai_or_revision(self):
        from app.core.token_estimator import tracked_ai_usage
        from app.models.analysis_summary import AnalysisSummary
        from app.services.ai.el_conversation import resolve_request
        from app.services.project_conversation import project_session

        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            user = User(id=1, email='review@example.invalid', hashed_password='unused')
            db.add_all([user, Project(id=1, name='Review', user_id=1),
                        Project(id=2, name='Other', user_id=1)])
            await db.flush()
            session = await project_session(db, 1, 1)
            other = await project_session(db, 2, 1)
            for revision, session_id in ((10, session.id), (11, session.id), (12, other.id)):
                db.add(AnalysisIteration(id=revision, session_id=session_id,
                    iteration_number=revision, trigger_type='el',
                    ai_parsed_devices=[{'name': f'MCB {revision}', 'quantity': 1}]))
            await db.commit()
            with patch('app.services.ai.el_conversation.ConnectionPoolService.get_ordered_connections',
                       side_effect=AssertionError('Review must not call AI')), tracked_ai_usage() as usage:
                for target, expected in ((10, 10), (12, None), (None, 11)):
                    context = {'iteration_id': target, 'quotation_iteration_id': 11, 'file_ids': [135]}
                    answer = await next_action(ChatRequest(project_id=1,
                        message='Kiểm tra lại bóc tách', context=context), None, db, user)
                    self.assertEqual(answer.get('iteration_id'), expected)
                    if expected is not None:
                        self.assertEqual(answer['action_type'], 'view_takeoff')
                        self.assertEqual(answer['devices'][0]['name'], f'MCB {expected}')
                fresh = await resolve_request(db, 'Bóc tách lại từ ảnh gốc', {'iteration_id': 10})
                self.assertTrue(fresh['fresh_takeoff'])
                self.assertEqual(usage['total_tokens'], 0)
            self.assertIsNone(await db.get(AnalysisSummary, 13))

    async def test_first_turn_to_persisted_bom_and_quotation(self):
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            user = User(id=1, email='test@example.invalid', hashed_password='unused')
            db.add_all([user, Project(id=1, name='Test', user_id=1)])
            await db.commit()
            answer = await next_action(ChatRequest(project_id=1, message='làm 1 tủ bơm luân phiên'), None, db, user)
            self.assertEqual(answer['action_type'], 'update_devices')
            self.assertIn('Giả định 2 bơm', answer['reply'])
            stored = await db.get(AnalysisIteration, answer['iteration_id'])
            self.assertEqual(stored.files_analyzed['file_ids'], [])
            self.assertEqual(stored.confidence_scores['panel_images'], {})
            self.assertEqual(stored.devices_after_validation, answer['devices'])
            rows = stored.devices_after_validation
            self.assertEqual(len(rows), 22)
            self.assertTrue(all(r['review_status'] == 'proposed' and not r.get('sku') and not r.get('in_a') for r in rows))
            for pump in ('Bơm 1', 'Bơm 2'):
                roles = Counter(r['category'] for r in rows if r.get('connected_load') == pump)
                self.assertEqual(roles, Counter({'CB':1, 'CONTACTOR':1, 'THERMAL_RELAY':1, 'SELECTOR':1,
                    'PUSH_BUTTON_ON':1, 'PUSH_BUTTON_OFF':1, 'INDICATOR':2, 'RELAY':1}))
            shared = [r['category'] for r in rows if not r.get('connected_load')]
            self.assertCountEqual(shared, ['CB','CONTROL_PROTECTION','ALTERNATING_RELAY','TERMINAL'])
            quote = build_quotation_rows(rows, {}, refresh_prices=False)
            items = [r for r in quote if r.get('row_type') == 'item' and not r.get('commercial_package')]
            self.assertEqual(sum(r['quantity'] for r in items), 22)
            self.assertCountEqual([r['name'] for r in items], [r['name'] for r in rows])
            self.assertFalse(any(r.get('assembly_component_key') for r in quote))

    def test_phase_and_pump_count(self):
        for phase in (1, 3):
            with self.subTest(phase=phase):
                result = simple_pump_proposal(f'Thiết kế tủ 3 bơm luân phiên {phase} pha')
                rows = physical_rows(result)
                counts = Counter()
                for r in rows:
                    counts[r['category']] += r['quantity']
                self.assertEqual(counts['CONTACTOR'], 3)
                self.assertEqual(counts['ALTERNATING_RELAY'], 1)
                self.assertEqual(counts['PHASE_RELAY'], int(phase == 3))
                self.assertEqual(counts['PILOT_LIGHT'], 3 if phase == 3 else 0)

    def test_custom_constraints_and_information_questions(self):
        for q in ('Tủ bơm luân phiên hoạt động thế nào?', 'Không làm tủ bơm luân phiên',
                  'Vẽ CAD tủ bơm luân phiên', 'Báo giá tủ bơm luân phiên'):
            self.assertFalse(requests_cabinet_bom(q), q)
        for suffix in (' dùng PLC', ' dùng biến tần', ' có sẵn phao', ' chạy đồng thời khi đầy bể', ' 7,5 kW'):
            q = 'Làm 1 tủ bơm luân phiên' + suffix
            self.assertTrue(requests_cabinet_bom(q))
            self.assertIsNone(simple_pump_proposal(q))

    def test_quantity_and_identity_validation(self):
        item = dict(name='Đèn', category='INDICATOR', spec=None, tag='H1', quantity=1)
        for qty in (None, 0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                physical_rows({'devices':[{**item, 'quantity': qty}]})
        with self.assertRaises(ValueError):
            physical_rows({'devices':[item, item]})
        self.assertEqual(len(physical_rows({'devices':[item, {**item, 'panel_code':'Tủ 2'}]})), 2)

    async def test_custom_proposal_repair_and_bounded_review(self):
        draft = {'devices':[dict(name='Bộ điều khiển', category='PLC', quantity=1)], 'reply':'Phương án PLC'}
        fixed = {**draft, 'devices':[*draft['devices'], dict(name='Nguồn PLC', category='POWER_SUPPLY', quantity=1)]}
        for final, accepted in (({'issues':[]}, True), ({'issues':['Thiếu nguồn']}, False)):
            replies = [draft, {'issues':['Thiếu nguồn PLC']}, fixed, final]
            mock = AsyncMock(side_effect=[(json.dumps(v), None) for v in replies])
            with patch('app.services.ai.cabinet_proposal.ConnectionPoolService.get_ordered_connections', return_value=[object()]),                  patch('app.services.ai.cabinet_proposal.ConnectionPoolService.call_with_fallback', mock):
                result = await cabinet_proposal(None, 'Thiết kế tủ có PLC')
            self.assertEqual(mock.await_count, 4)
            self.assertIn('Thiếu nguồn PLC', mock.await_args_list[2].kwargs['prompt'])
            if accepted:
                self.assertEqual(len(result['devices']), 2)
            else:
                self.assertEqual(result['processing_status'], 'needs_review')
                self.assertNotIn('devices', result)


def starter(pump='Bơm 1', **extra):
    return dict(category='DOL', name='Khởi động trực tiếp', connected_load=pump, panel_code='P',
                quantity=1, **extra)


def components(row):
    return row['source_observations']['motor_starter']['components']


class PhotoRegions(unittest.IsolatedAsyncioTestCase):
    def test_dol_component_analysis_does_not_force_panel_reread(self):
        from app.services.ai.table_image_context import schedule_review_notes

        rows = [{'category': 'DOL', 'tag': 'L1'}, {'category': 'DOL', 'tag': 'L2'}]
        issue = {'field': 'devices', 'device_indices': [0, 1],
                 'reason': 'Thiếu Contactor trong hai bộ DOL (L1 và L2).'}
        blocking, notes = schedule_review_notes([issue], rows)
        self.assertEqual(blocking, [])
        self.assertEqual(notes[0]['basis'], 'technical_analysis')
        grounded = {**issue, 'source_text': 'Contactor K1'}
        self.assertEqual(schedule_review_notes([grounded], rows)[0], [grounded])
        design_issues = [
            {**issue, 'field': 'category', 'reason': 'Nếu là assembly nên dùng category DOL_STARTER'},
            {'field': 'quantity', 'device_indices': [], 'reason': 'Thường dùng nguồn DC 24V nhưng không thấy trên sơ đồ'},
        ]
        self.assertFalse(schedule_review_notes(design_issues, rows)[0])
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'panel.png'
        Image.new('RGB', (800, 500), 'white').save(self.path)

    async def test_regions_keep_context_without_truncation_or_ocr(self):
        responses = []
        async def vision(path, prompt, **kwargs):
            if prompt.startswith('Nhận diện vùng'):
                return json.dumps({'panel_context': 'Thanh cái chung T0', 'regions': [
                    {'box_2d': [0, i * 125, 1000, (i + 1) * 125], 'rotation_degrees': 0, 'connections': f'Điểm nối {i}'}
                    for i in range(8)
                ]})
            if prompt.startswith('Kiểm kê'):
                return '{"issues":[]}'
            responses.append(prompt)
            return '{"devices":[],"boxes":[]}'

        with patch('app.services.ai.table_image_context.read_panel_text') as ocr:
            await extract_regions(self.path, 'Bóc tách tủ', vision, photo_labels=True, fast_mode=True)
            ocr.assert_not_called()
        self.assertEqual(len(responses), 8)
        for i, prompt in enumerate(responses):
            self.assertIn('Thanh cái chung T0', prompt)
            self.assertIn(f'Điểm nối {i}', prompt)

    async def test_photo_rereads_phase_symbols_and_reuses_ocr_for_retry(self):
        phase_label = ([[100, 80], [180, 80], [180, 88], [100, 88]], '3x2A-250V Đ V X', '0.99')
        breakers = [(tag, 'MCB-3P-16A-6KA') for tag in ('L1', 'L2', 'P1')]
        calls = []

        async def vision(path, prompt, **kwargs):
            if prompt.startswith('Đọc cụm nhỏ'):
                calls.append('crop')
                with Image.open(path) as crop:
                    self.assertLess(crop.width, 800)
                return json.dumps({'has_selector': False, 'devices': [
                    {'category': 'FUSE', 'quantity': 3, 'spec': '2A-250V', 'observed_text': '3x2A-250V', 'box_2d': [480, 100, 650, 420]},
                    {'category': 'LIGHT', 'quantity': 3, 'observed_text': 'Đ V X', 'box_2d': [480, 430, 650, 900]},
                ]})
            if prompt.startswith('Kiểm kê'):
                calls.append('review')
                self.assertNotIn('PHASE SELECTOR SWITCH', prompt)
                self.assertNotIn('CONTACT BLOCK', prompt)
                return '{"issues":[]}'
            calls.append('whole')
            misread_phase = [{'category': 'PHASE SELECTOR SWITCH', 'name': 'Công tắc', 'spec': '3x2A-250V', 'quantity': 1}]
            if calls.count('whole') == 2:
                misread_phase = [
                    {'category': 'CONTACT BLOCK', 'name': 'Tiếp điểm', 'spec': '3x2A-250V', 'quantity': 1},
                    *[{'category': 'LIGHT', 'name': 'Đèn báo pha', 'tag': tag, 'quantity': 1} for tag in ('Đ', 'V', 'X')],
                ]
            return json.dumps({'devices': [
                *misread_phase,
                *[{'category': 'MCB', 'name': 'MCB', 'tag': tag, 'spec': '3P 16A 6kA', 'quantity': 1} for tag, _ in breakers],
            ]})

        cache = {}
        with patch('app.services.ai.table_image_context.read_panel_text', return_value=([phase_label], 0)) as ocr, \
                patch('app.services.ai.table_image_context.printed_breaker_rows', return_value=breakers):
            for _ in range(2):
                result = await extract_regions(self.path, 'Bóc tách tủ', vision, photo_labels=True, photo_table=True,
                                               photo_text_cache=cache, fast_mode=True)
                self.assertEqual(Counter((row['category'], row['quantity']) for row in result['devices']),
                                 Counter({('FUSE', 3): 1, ('LIGHT', 3): 1, ('MCB', 1): 3}))
                self.assertEqual(len(result['boxes']), 2)
            ocr.assert_called_once()
        self.assertEqual(calls, ['whole', 'crop', 'review'] * 2)

    async def test_provider_rejection_skips_review_when_every_read_failed(self):
        vision = AsyncMock(side_effect=AIVisionError('Kiro trả về HTTP 402 khi gọi model.'))
        with self.assertRaisesRegex(AIVisionError, 'HTTP 402'):
            await extract_regions(self.path, 'Bóc tách tủ', vision, whole_panel=True)
        vision.assert_awaited_once()

    async def test_photo_restores_only_dol_anchored_to_feeder_rows(self):
        from app.services.ai.table_image_context import printed_starter_rows

        def label(text, x, y):
            return ([[x-5, y-3], [x+5, y-3], [x+5, y+3], [x-5, y+3]], text, .9)

        breakers = [(tag, 'MCB-3P-16A-6KA') for tag in ('L1', 'L2', 'P1')]
        text_rows = [
            *(label(tag, 310, y) for tag, y in zip(('L1', 'L2', 'P1'), (160, 190, 250))),
            *(label('MCB-3P-16A-6KA', 170, y-5) for y in (160, 190, 250)),
            label('MCCB-3P-25A-15KA', 80, 220), label('3x2A-250VDVX', 65, 120),
            label('DOL', 270, 167), label('DOL', 270, 197), label('DOL', 270, 225),
        ]
        self.assertEqual(set(printed_starter_rows(text_rows, breakers, 0, (800, 500))), {'L1', 'L2'})
        calls = []

        async def vision(path, prompt, **kwargs):
            if prompt.startswith('Kiểm kê'):
                calls.append('review')
                self.assertIn('Bộ khởi động trực tiếp', prompt)
                return json.dumps({'issues': [{'region_id': '0', 'field': 'connected_load',
                    'device_indices': [0], 'source_value': 'Bơm 1', 'source_text': 'Bơm 1',
                    'reason': 'Tên tải trên bản vẽ khác danh mục'},
                    {'region_id': '0', 'field': 'spec', 'device_indices': [3],
                     'reason': 'DOL không ghi định mức bên trong, cần rà soát khi chọn mã'},
                    {'region_id': '0', 'field': 'quantity', 'device_indices': [],
                     'reason': 'Ghi chú công suất tổng cần đối chiếu với các dòng thiết bị.'}]})
            calls.append('whole')
            return json.dumps({'devices': [
                *[{'category': 'MCB', 'name': 'MCB cấp DOL', 'tag': tag, 'spec': '3P 16A 6kA',
                   'quantity': 1, 'connected_load': 'Phụ tải'} for tag, _ in breakers],
                {'category': 'DOL', 'name': 'Khởi động trực tiếp', 'tag': 'DOL L1', 'quantity': 1},
                {'category': 'MCCB', 'name': 'MCCB', 'spec': '3P 25A 15kA', 'quantity': 1},
                {'category': 'FUSE', 'name': 'Cầu chì', 'spec': '2A 250V', 'quantity': 3},
                {'category': 'LIGHT', 'name': 'Đèn báo pha', 'quantity': 3},
            ]})

        with patch('app.services.ai.table_image_context.read_panel_text', return_value=(text_rows[:-1], 0)), \
                patch('app.services.ai.table_image_context.printed_breaker_rows', return_value=breakers):
            result = await extract_regions(self.path, 'Bóc tách tủ', vision,
                                           photo_labels=True, photo_table=True, fast_mode=True)
        starters = [row for row in result['devices'] if row['category'] == 'DOL']
        self.assertEqual([row['tag'] for row in starters], ['L1', 'L2'])
        self.assertEqual(starters[1]['record_kind'], 'assembly')
        self.assertEqual(starters[1]['quantity'], 1)
        self.assertEqual(len(result['boxes']), 8)
        self.assertTrue(all(b['text_box_2d'] and b['geometry_source'] == 'ocr_schedule' for b in result['boxes']))
        self.assertEqual(starters[1]['source_observations']['coverage_review']['status'], 'needs_review')
        self.assertTrue(starters[1]['source_observations']['coverage_review']['inventory_confirmed'])
        self.assertEqual(len(starters[1]['source_observations']['coverage_review']['analysis_notes']), 1)
        self.assertEqual(len(starters[1]['source_observations']['coverage_review']['issues']), 2)
        self.assertEqual(calls, ['whole', 'review'])
        from app.services.ai.motor_starter_context import expand_motor_starters_to_devices
        for row in result['devices']:
            row['panel_code'] = 'Test'
        expanded = expand_motor_starters_to_devices(result['devices'])
        self.assertCountEqual([(row['category'], row.get('tag')) for row in expanded],
                              [('MCB', 'L1'), ('MCB', 'L2'), ('MCB', 'P1'), ('DOL', 'L1'), ('DOL', 'L2'),
                               ('MCCB', None), ('FUSE', None), ('LIGHT', None)])
        self.assertTrue(all(row['source_observations']['motor_starter']['components']
                            for row in expanded if row['category'] == 'DOL'))

    def test_scoped_inventory_proof_allows_metadata_review_without_recount(self):
        from types import SimpleNamespace
        from app.services.ai.scoped_validation import seal_scoped_validation, source_revision

        region = [0, 0, 1, 1]
        file = SimpleNamespace(id=1, file_path=str(self.path))
        panel = {'source_file_id': 1, 'source_page': 1, 'panel_code': 'P',
                 'source_region': region, 'rotation_deg': 0}
        row = {'source_file_id': 1, 'source_page': 1, 'panel_code': 'P', 'tag': 'L1',
               'category': 'DOL', 'quantity': 1,
               'evidence_region': {'frame': 'selected_panel', 'source_region': region,
                                   'rotation_deg': 0, 'status': 'unverified'},
               'source_observations': {'source_revision': source_revision(self.path),
                   'audit_observed': None, 'coverage_review': {'status': 'needs_review',
                       'inventory_confirmed': True, 'read_failed': False}}}
        observation = {'tool': 'read_project_sources', 'arguments': {'file_ids': [1],
            'source_page': 1, 'source_region': region, 'rotation_deg': 0}}
        proof = seal_scoped_validation([file], [panel], [row])
        self.assertIsNotNone(proof)
        self.assertTrue(proof.matches([file], [row], [observation]))
        self.assertFalse(proof.matches([file], [{**row, 'quantity': 2}], [observation]))
        self.assertFalse(proof.matches([file], [row], [{**observation, 'arguments': {
            **observation['arguments'], 'rotation_deg': 90}}]))

    async def test_phase_crop_does_not_require_dol_from_elsewhere(self):
        from app.services.ai.regional_takeoff import read_printed_phase_group
        labels = {'breaker': 'MCCB-3P-25A-15KA', 'phase_group': (3, '2A-250V'),
                  'phase_group_polygon': [[100,80],[180,80],[180,88],[100,88]],
                  'dol_count': 2, 'dol_rows': {'L1': {}, 'L2': {}}}
        vision = AsyncMock(return_value=json.dumps({'has_selector': False, 'devices': [
            {'category': 'FUSE', 'quantity': 3, 'spec': '3x2A 250V',
             'observed_text': '3x2A-250V', 'box_2d': [200,100,400,300]},
            {'category': 'LIGHT', 'quantity': 3, 'observed_text': 'Đ V X',
             'box_2d': [200,400,400,800]},
        ]}))
        with Image.open(self.path) as image:
            result = await read_printed_phase_group(image, self.path.with_name('phase.png'), labels, vision)
        self.assertIsNotNone(result)
        self.assertCountEqual([(r['category'],r['quantity']) for r in result[0]],
                              [('FUSE',3),('LIGHT',3)])


class Drawing(unittest.TestCase):
    def test_diagonal_crop_preserves_both_ends_and_excludes_adjacent_row(self):
        import base64
        from io import BytesIO
        from app.services.ai.schedule_crop_geometry import enclosing_quad, crop_quad, quad_box
        from app.services.ai.evidence_preview import device_preview

        image = Image.new('RGB', (800, 400), 'white')
        draw = ImageDraw.Draw(image)
        # The same physical wire slopes downward across the photograph.
        draw.line([(100,100),(700,160)], fill='black', width=5)
        draw.ellipse((100,95,111,106), outline='black', width=3)
        draw.ellipse((689,155,700,166), outline='black', width=3)
        draw.line([(100,128),(700,188)], fill='red', width=5)
        points = [[125,237.5],[875,387.5],[875,415],[125,265]]
        quad = enclosing_quad(points, .20, image.size, 4)
        crop = crop_quad(image, quad)
        self.assertIsNotNone(crop)
        self.assertGreater(quad[1][1], quad[0][1] + 100)
        self.assertLess(crop.height, 30)
        self.assertNotIn((255,0,0), list(crop.get_flattened_data()))
        # Both ends are retained instead of being cut off by a horizontal band.
        self.assertTrue(any(max(pixel)<70 for pixel in crop.crop((0,0,24,crop.height)).get_flattened_data()))
        self.assertTrue(any(max(pixel)<70 for pixel in crop.crop((crop.width-24,0,crop.width,crop.height)).get_flattened_data()))
        region = {'geometry_source':'ocr_schedule','symbol_box_2d':quad_box(quad),
                  'crop_quads':{'symbol_box_2d':quad}}
        parts = device_preview(image, region, tight=True)
        self.assertEqual(parts[-1]['kind'], 'source_location')
        exported = Image.open(BytesIO(base64.b64decode(parts[0]['evidence_image'].split(',')[1])))
        self.assertEqual(exported.size, crop.size)

    def test_schedule_row_includes_starter_and_printed_reserve_load(self):
        from app.services.ai.table_image_context import seed_schedule_crops
        from app.services.ai.schedule_crop_geometry import quad_box

        image = Image.new('RGB', (1000, 1000), 'white')
        def label(text,x,y,w=30,h=12):
            return ([[x,y], [x+w,y], [x+w,y+h], [x,y+h]], text, .93)
        expected = [(tag,'MCB-3P-16A-6KA') for tag in ('L1','L2','P1','DP')]
        text_rows = []
        rows = []
        for (tag,rating), y, load in zip(expected,(150,250,350,450),('BƠM 1','BƠM 2','QUẠT','DỰ PHÒNG')):
            text_rows += [label(rating,120,y,120),label(tag,350,y+20),label(load,780,y+20,100)]
            rows.append({'category':'MCB','tag':tag,'spec':rating,'connected_load':load if tag!='DP' else None})
        text_rows.append(label('DOL',300,177,22,12))
        rows.append({'category':'DOL','tag':'L1','spec':'DOL','connected_load':'BƠM 1'})
        labels = {'dol_rows':{'L1':{'text_box_2d':[177,300,189,322]}}}
        part = {'devices':rows,'boxes':[]}
        seed_schedule_crops(part,text_rows,0,image.size,expected,labels,image=image)
        by_id = {int(box['device_id']):box for box in part['boxes']}
        self.assertEqual(rows[3]['connected_load'],'DỰ PHÒNG')
        self.assertEqual(by_id[0]['branch_quad'],by_id[4]['branch_quad'])
        self.assertGreaterEqual(quad_box(by_id[0]['branch_quad'])[2],quad_box(by_id[4]['crop_quads']['symbol_box_2d'])[2])

    def test_missing_feeder_tag_is_read_from_local_cell(self):
        from app.services.ai.table_image_context import printed_breaker_rows, recover_feeder_tags

        def label(value,x,y):
            return ([[x-8,y-4],[x+8,y-4],[x+8,y+4],[x-8,y+4]],value,.9)
        rows = [label('MCB-3P-16A-6KA',180,y-12) for y in (300,350,400)]
        rows += [label(tag,350,y) for tag,y in zip(('L1','L2','L3'),(300,350,400))]
        rows.append(label('RCBO-1P+N-16A-6KA-30MA',180,438))
        image=Image.new('RGB',(1000,1000),'white')
        expected=printed_breaker_rows(rows,0,image.size)
        local_result=label('S1',27,27)
        with patch('app.services.ai.table_image_context.read_panel_text', return_value=([local_result],0)) as ocr:
            recovered=recover_feeder_tags(image,rows,0,expected)
        ocr.assert_called_once()
        self.assertIn(('S1','RCBO-1P+N-16A-6KA-30MA'),printed_breaker_rows(recovered,0,image.size))

    def test_schedule_crop_keeps_symbol_and_tag_separate_and_avoids_adjacent_row(self):
        import base64
        from io import BytesIO
        from app.services.ai.evidence_preview import device_preview

        image = Image.new('RGB', (1000, 1000), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle((100, 100, 200, 140), fill='black')
        draw.rectangle((211, 111, 235, 129), fill='black')
        draw.rectangle((80, 151, 240, 164), fill='red')
        region = {'geometry_source': 'ocr_schedule',
                  'symbol_box_2d': [100,100,140,200],
                  'text_box_2d': [100,100,110,200],
                  'tag_box_2d': [111,211,129,235]}
        crops = device_preview(image, region, tight=True)
        self.assertEqual(len(crops), 2)
        self.assertEqual(crops[1]['source_parts'], ['tag_box_2d'])
        first = Image.open(BytesIO(base64.b64decode(crops[0]['evidence_image'].split(',')[1])))
        self.assertLessEqual(first.height, 60)
        self.assertNotIn((255,0,0), list(first.convert('RGB').get_flattened_data()))

    def test_detects_and_rectifies_skewed_photo_frame(self):
        image = Image.new('RGB', (800, 500), 'white')
        self.assertIsNone(find_drawing_quad(image))
        ImageDraw.Draw(image).polygon([(60, 85), (750, 120), (716, 440), (95, 454)], outline='black', width=5)
        quad = find_drawing_quad(image)
        self.assertIsNotNone(quad)
        self.assertGreater(quad[1][1], quad[0][1] + .03)
        self.assertNotEqual(rectify_drawing_crop(image, quad).size, image.size)

    def test_unknown_branch_and_cross_panel_controls(self):
        a, b, c = starter(), starter('Bơm 2'), starter()
        c['panel_code'] = 'Q'
        rows = [a, b, c, dict(category='INDICATOR', name='Đèn RUN', quantity=1, panel_code='P')]
        enrich_motor_starters(rows)
        for part in (a, b):
            info = part['source_observations']['motor_starter']
            self.assertEqual(info['control_analysis']['unassigned_panel_controls'][0]['roles'], ['RUN'])
            self.assertNotIn('RUN', info['control_analysis']['present_roles'])
            self.assertTrue(any('chưa ghi tải' in note for note in info['missing_inputs']))
        self.assertEqual(sum(p['category']=='INDICATOR' for p in components(c)), 2)
        self.assertEqual(sum(p['category']=='CONTROL_PROTECTION' for row in (a,b,c) for p in components(row)), 2)

    def test_ai_components_and_dedicated_drive_are_not_counted_twice(self):
        a = starter(device_assessment={'assembly_components':[
            dict(category='CONTACTOR', name='Contactor KM1', quantity=1),
            dict(category='INDICATOR', name='Đèn RUN', quantity=1)]},
            circuit_context={'control_voltage_v':24}, notes='Điều khiển 24VDC')
        enrich_motor_starters([a])
        self.assertEqual(sum(p['category']=='CONTACTOR' for p in components(a)), 1)
        self.assertEqual([p['spec'] for p in components(a) if 'TRIP' in p['name']], ['24VDC'])
        drive = physical_rows({'devices':[dict(category='VFD', name='Biến tần', quantity=1)]})[0]
        enrich_motor_starters([drive])
        self.assertNotIn('motor_starter', drive['source_observations'])

    def test_feeder_ratings_against_published_catalog(self):
        catalog = published_rows()
        self.assertTrue(catalog)
        for rating in (10, 16, 32):
            label = f'MCB 1P {rating}AT/63AF 6kA'
            row = normalize_scoped_row(dict(category='MCB', name='MCB', spec=label, observed_text=label,
                                            brand='LS', quantity=1))
            self.assertEqual((row['in_a'], row['poles']), (rating, 1))
            self.assertGreater(match_device(row, catalog)['candidate_count'], 0)

    def test_keep_standalone_fuse_and_colored_run_lamps(self):
        rows = [dict(category='FUSE', name='Cầu chì bảo vệ đèn báo pha', quantity=3),
                dict(category='LIGHT', name='Đèn xanh báo chạy', tag='H1'),
                dict(category='LIGHT', name='Đèn đỏ báo sự cố', tag='H2'),
                dict(category='PILOT_LIGHT', name='Đèn báo pha', quantity=3)]
        result = split_and_normalize_metering_pilot_lights(rows)
        self.assertEqual(len(result), 4)
        self.assertEqual(result[0]['category'], 'FUSE')
        self.assertEqual([r['tag'] for r in result[1:3]], ['H1','H2'])

    def test_itemized_dol_power_and_branch_breaker(self):
        a, b = starter(), starter('Bơm 2')
        branch = dict(category='MCB', name='CB cấp DOL', connected_load='Bơm 1', panel_code='P')
        rows = [a, b, branch, dict(category='CONTACTOR', name='KM1', connected_load='Bơm 1', panel_code='P'),
                dict(category='THERMAL_RELAY', name='FR1', connected_load='Bơm 1', panel_code='P')]
        enrich_motor_starters(rows)
        self.assertFalse(branch.get('source_observations'))
        self.assertFalse({'CONTACTOR','OVERLOAD_PROTECTION'} & {p['category'] for p in components(a)})
        self.assertTrue({'CONTACTOR','OVERLOAD_PROTECTION'} <= {p['category'] for p in components(b)})

    def test_phase_from_upstream_with_earth_conductor(self):
        a = starter(upstream_device='Q1', circuit_context={'cable_spec':'(3x2.5)+(1x2.5)E'})
        rows = [a,dict(category='MCB', name='MCB', tag='Q1', panel_code='P', poles=3)]
        enrich_motor_starters(rows)
        self.assertEqual(components(a)[0]['selection_context']['phase'], '3P')
        self.assertFalse({'SELECTOR','ALTERNATING_RELAY','RELAY'} & {p['category'] for p in components(a)})
        self.assertFalse(a['source_observations']['motor_starter']['accessory_proposals'])
    def test_phase_lights_and_partial_branch_controls(self):
        a, b = starter(), starter('Bơm 2')
        rows = [a,b,dict(category='PILOT_LIGHT', name='Đèn báo pha'),
                     dict(category='FUSE', name='Cầu chì đèn báo pha'),
                     dict(category='INDICATOR', name='Đèn báo chạy', connected_load='Bơm 1'),
                     dict(category='PUSH_BUTTON_ON', name='Nút chạy', connected_load='Bơm 1')]
        for row in rows:
            row['panel_code'] = 'P'
        for _ in range(2):
            enrich_motor_starters(rows)
            self.assertCountEqual([p['category'] for p in components(a)], ['CONTACTOR','OVERLOAD_PROTECTION',
                                  'CONTROL_PROTECTION','PUSH_BUTTON_OFF','INDICATOR'])
            self.assertIn('TRIP', next(p['name'] for p in components(a) if p['category']=='INDICATOR'))
            self.assertCountEqual([p['category'] for p in components(b)], ['CONTACTOR','OVERLOAD_PROTECTION',
                                  'PUSH_BUTTON_ON','PUSH_BUTTON_OFF','INDICATOR','INDICATOR'])

    def test_multiple_sets_shared_and_explicit_relays(self):
        a = starter(notes='Bơm luân phiên', circuit_context={'phase':'3P'})
        a['quantity'] = 2
        rows = [a, dict(category='RELAY', name='Rơ le luân phiên', panel_code='P'),
                dict(category='MCB', name='CB điều khiển', panel_code='P')]
        enrich_motor_starters(rows)
        materialize_selected_accessories(rows)
        parts = a['accompanying_accessories']
        self.assertNotIn('ALTERNATING_RELAY', [p['category'] for p in parts])
        self.assertNotIn('CONTROL_PROTECTION', [p['category'] for p in parts])
        for cat, qty in [('PHASE_RELAY',1), ('CONTACTOR',2), ('RELAY',2), ('SELECTOR',2)]:
            self.assertEqual([p['quantity'] for p in parts if p['category']==cat], [qty])

    def test_unknown_supply_and_installed_standby(self):
        a = starter('Bơm dự phòng', notes='Bơm luân phiên')
        enrich_motor_starters([a])
        self.assertFalse(a['source_observations']['motor_starter']['is_spare'])
        self.assertIsNone(components(a)[0]['poles'])
        self.assertNotIn('PHASE_RELAY', [p['category'] for p in components(a)])
        self.assertTrue(all('380' not in str(p['selection_requirements']) for p in components(a)))

    def test_catalog_rating_and_partial_explicit_assembly(self):
        a = starter(circuit_context={'motor_rated_current_a':12,'phase':'3P','motor_voltage_v':230},
                    motor_power_kw=3, source_observations={'motor_starter':{'components':[
                        dict(category='PUSH_BUTTON_ON', name='Nút chạy', quantity=1, basis='source')]}})
        enrich_motor_starters([a])
        parts = components(a)
        self.assertEqual(sum(c['category']=='PUSH_BUTTON_ON' for c in parts),1)
        contactor = next(c for c in parts if c['category']=='CONTACTOR')
        self.assertEqual(contactor['selection_context']['motor_rated_current_a'],12)
        self.assertEqual(contactor['poles'],3)
        self.assertIn('3P',contactor['spec'])
        self.assertIn('PUSH_BUTTON_OFF',[c['category'] for c in parts])

