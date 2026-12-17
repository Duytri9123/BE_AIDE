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


class Drawing(unittest.TestCase):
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

