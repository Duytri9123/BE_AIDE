"""Audit the exact exported device preview, rather than a different intermediate crop."""
import base64
import asyncio
import io
import json
import os
import tempfile
from collections import Counter
from PIL import Image, ImageDraw, ImageOps
from app.schemas.ai import ExtractedDeviceSchema
from app.services.ai.evidence_crops import evidence_crop_pixels
from app.services.ai.evidence_preview import device_preview
from app.services.ai.response_parser import ResponseParserService
from app.services.ai.el_progress import run_step
from app.core.exceptions import AIVisionError
from app.services.ai.material_note_evidence import material_annotation


async def audit_device_previews(image, call_image, devices, payload, *, concurrency=4, cache_scope=None, batch_size=8):
    proposals = [r for r in payload.get('boxes', []) if isinstance(r, dict)]
    counts = Counter(str(r.get('device_id')) for r in proposals)
    rows = {}
    for row in proposals:
        identity = str(row.get('device_id'))
        if counts[identity] != 1 or not identity.isdigit() or int(identity) >= len(devices):
            continue
        row = dict(row)
        device=devices[int(identity)]
        branch_tags=((getattr(device,'source_observations',None) or {}).get('linked_device') or {}).get('branch_tags')
        if not device.tag and not branch_tags:
            row['tag_box_2d']=None
        note=(getattr(device,'source_observations',None) or {}).get('material_annotation') or material_annotation(
            {'name':device.name,'category':getattr(device,'category',''),'quantity':device.quantity,
             'observed_text':(getattr(device,'source_observations',None) or {}).get('observed_text')})
        if note:
            row['evidence_kind']='material_note'
            row['material_annotation']=note
            row['symbol_box_2d']=row.get('text_box_2d')
        try:
            for key in ('symbol_box_2d', 'text_box_2d', 'tag_box_2d', 'load_box_2d', 'group_reference_box_2d'):
                row[key] = ExtractedDeviceSchema.normalize_evidence_box(row.get(key))
        except (ValueError, TypeError, OverflowError):
            continue
        # Missing proposal flags must not prevent an independent pixel check.
        # An explicit rejection still requires relocation before checking again.
        if row.get('verified') is False or row.get('symbol_verified') is False and not note or not row.get('symbol_box_2d') or not row.get('text_box_2d'):
            row['verified'] = False
            row['audit_reason'] = row.get('reason') or 'Vị trí đề xuất chưa đủ ký hiệu và nhãn để kiểm chứng.'
            rows[identity] = row
            continue
        row.update(verified=True, symbol_verified=True)
        rows[identity] = row
    # Reused text coordinates are shared-header claims even if the model omitted
    # the flag. They still need an independent branch/group relationship check.
    for identity, row in rows.items():
        if row.get('text_box_2d') and any(
                other_id != identity and other.get('text_box_2d') == row['text_box_2d']
                and other.get('symbol_box_2d') != row.get('symbol_box_2d')
                for other_id, other in rows.items()):
            row['shared_label'] = True
    from app.services.ai.audit_checkpoint import AuditCheckpoint
    checkpoint = AuditCheckpoint(image, cache_scope)
    identities = []
    for identity, row in rows.items():
        if row.get('verified') is True:
            cached = await checkpoint.get(identity, devices[int(identity)], row)
            if cached is not None:
                rows[identity] = cached
            else:
                identities.append(identity)
    semaphore = asyncio.Semaphore(max(3, min(concurrency, 6)))
    retryable_batches = []
    compact_schedule = bool(identities) and all(rows[i].get('geometry_source') == 'ocr_schedule' for i in identities)

    async def audit_batch(batch, *, retry=False, batch_index=0, total_batches=1):
        async with semaphore:
            row_h = 420 if compact_schedule else 560
            context_top = row_h//2
            sheet = Image.new('RGB', (1600, row_h*len(batch)), 'white')
            draw = ImageDraw.Draw(sheet)
            requests = []
            for local, identity in enumerate(batch):
                row = rows[identity]
                device = devices[int(identity)]
                proposed_preview={**row,'load_verified':bool(device.connected_load and row.get('load_box_2d') and row.get('relationship_evidence'))}
                previews = device_preview(image, proposed_preview, tight=True, include_location=False)
                if not previews:
                    row['verified'] = False
                    continue
                # Audit every exported part for this device, including distant tag/text crops.
                tile_height = max(1, (row_h - 46) // ((len(previews)+1)//2))
                exported_parts = []
                for part_index, part in enumerate(previews):
                    data = base64.b64decode(part['evidence_image'].split(',')[1])
                    preview = Image.open(io.BytesIO(data)).convert('RGB')
                    preview = ImageOps.contain(preview, (490, max(1, tile_height-16)), Image.Resampling.LANCZOS)
                    tile_x, tile_y = 8+(part_index%2)*504, local*row_h+26+(part_index//2)*tile_height
                    keys=part.get('source_parts') or []
                    role = ('CONTEXT' if part.get('kind')=='relationship' else 'LOAD' if part.get('kind')=='load'
                        else 'MATERIAL_NOTE' if row.get('evidence_kind')=='material_note'
                        else 'LABELED_BLOCK' if 'symbol_box_2d' in keys and row.get('source_annotation') in {'adjacent_control_functions','native_control_label'}
                        else 'SYMBOL' if 'symbol_box_2d' in keys else 'TAG' if 'tag_box_2d' in keys else 'RATING')
                    draw.text((tile_x, tile_y), f'ID {identity}/P{part_index}/{role}', fill='black')
                    sheet.paste(preview, (tile_x, tile_y+14))
                    exported_parts.append({'part': part_index, 'role': role, 'label': part.get('label')})
                draw.text((8, local*row_h+4), 'ID '+identity+' - EXPORTED', fill='black')
                draw.text((1030,local*row_h+4),'SOURCE / RED BOX',fill='black')
                parts = [row[k] for k in ('symbol_box_2d', 'text_box_2d', 'tag_box_2d', 'load_box_2d') if row.get(k)]
                box = [min(b[0] for b in parts), min(b[1] for b in parts),
                       max(b[2] for b in parts), max(b[3] for b in parts)]
                context = [max(0, box[0]-25), max(0, box[1]-25), min(1000, box[2]+25), min(1000, box[3]+25)]
                pixels = evidence_crop_pixels(context, *image.size)
                if pixels:
                    draw.text((1030,local*row_h+context_top),'WIRE / LOAD CONTEXT',fill='black')
                    detail = ImageOps.contain(image.crop(pixels), (550, row_h-context_top-25), Image.Resampling.LANCZOS)
                    sheet.paste(detail, (1030, local*row_h+context_top+14))
                # A distant vertical load label must not shrink the source glyph
                # to a few pixels. Give the verifier a separate local source view.
                symbol = row['symbol_box_2d']
                near = [max(0, symbol[0]-35), max(0, symbol[1]-35),
                        min(1000, symbol[2]+35), min(1000, symbol[3]+35)]
                near_pixels = evidence_crop_pixels(near, *image.size)
                if near_pixels:
                    closeup = image.crop(near_pixels)
                    source_height = context_top-35
                    detail = ImageOps.contain(closeup, (550, round(source_height*.6) if row.get('group_reference_box_2d') else source_height), Image.Resampling.LANCZOS)
                    sx, sy = detail.width/closeup.width, detail.height/closeup.height
                    outline = [(symbol[1]*image.width/1000-near_pixels[0])*sx,
                               (symbol[0]*image.height/1000-near_pixels[1])*sy,
                               (symbol[3]*image.width/1000-near_pixels[0])*sx,
                               (symbol[2]*image.height/1000-near_pixels[1])*sy]
                    quad = (row.get('crop_quads') or {}).get('symbol_box_2d')
                    if quad:
                        polygon = [((x*image.width/1000-near_pixels[0])*sx,
                                    (y*image.height/1000-near_pixels[1])*sy) for x,y in quad]
                        ImageDraw.Draw(detail).line(polygon + [polygon[0]], fill='red', width=2)
                    else:
                        ImageDraw.Draw(detail).rectangle(outline, outline='red', width=2)
                    sheet.paste(detail, (1030, local*row_h+24))
                if row.get('audit_comparison_box_2d') or row.get('group_reference_box_2d'):
                    reference = evidence_crop_pixels(row.get('audit_comparison_box_2d') or row['group_reference_box_2d'], *image.size)
                    if reference:
                        caption='REF GROUP'
                        reference_top = 30+round((context_top-35)*.6)
                        draw.text((1030,local*row_h+reference_top),caption,fill='black')
                        detail = ImageOps.contain(image.crop(reference), (550, max(20,context_top-reference_top-18)), Image.Resampling.LANCZOS)
                        sheet.paste(detail, (1030, local*row_h+reference_top+15))
                device = devices[int(identity)]
                requests.append({'device_id': identity, 'shared_label': row.get('shared_label') is True, 'name': device.name, 'tag': device.tag, 'spec': device.spec, 'in_a':getattr(device,'in_a',None),'poles':getattr(device,'poles',None),'icu_ka':getattr(device,'icu_ka',None), 'quantity': device.quantity, 'unit': device.unit, 'drawing_quantity': getattr(device,'drawing_quantity',None), 'quantity_basis': getattr(device,'quantity_basis',None), 'connected_load': device.connected_load, 'load_label': row.get('load_label'), 'relationship_evidence': row.get('relationship_evidence')})
                requests[-1]['exported_parts'] = exported_parts
                requests[-1]['linked_device'] = (getattr(device,'source_observations',None) or {}).get('linked_device')
                requests[-1]['source_annotation'] = row.get('source_annotation')
                requests[-1]['has_comparison_reference']=bool(row.get('audit_comparison_box_2d'))
                requests[-1]['material_annotation']=row.get('material_annotation')
                requests[-1]['quantity_review']=getattr(device,'quantity_review',None)
                row['verified'] = False
            if not requests:
                return
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as handle:
                path = handle.name
            try:
                sheet.save(path)
                batch_detail = f'Nhóm {batch_index + 1}/{total_batches}' if total_batches > 1 else ''
                raw = await run_step('Đang đối chiếu ảnh và dây nối: ' + ', '.join(str(r['tag'] or r['name']) for r in requests), call_image(path,
                    'Kiểm ảnh xuất (trái) với ảnh nguồn khung đỏ & ngữ cảnh dây (phải). '
                    'Mỗi PART theo vai trò trong exported_parts: SYMBOL/LABELED_BLOCK chứa ký hiệu/ô thật; RATING chứa định mức; TAG chứa mã lộ; LOAD/CONTEXT chứa nhãn tải & dây nối; MATERIAL_NOTE là ghi chú vật tư có số lượng. '
                    'Không bắt RATING/TAG có ký hiệu; không tự thêm thông số không thấy (như 220V đèn, 5A đồng hồ) và ghi lỗi vào unsupported_claims nếu ứng viên bịa thông số. '
                    'Sơ đồ một sợi cho phép 1 ký hiệu đại diện thiết bị 2P/3P/4P và chữ/dây chồng lấn như nguồn (source_overlap=true, identity_unambiguous=true nếu đọc rõ đúng nhánh). '
                    'Với tag: kiểm đúng mã lộ (không cần tên tải nếu có ảnh LOAD riêng); với tải: load_matches & relationship_verified=true khi thấy nhãn và lần được dây; với shared_label=true: kiểm tiêu đề chung và quan hệ nhóm. '
                    'Trả JSON {"checks":[{"device_id":"0","matches":true,"symbol_complete":true,"label_complete":true,"note_complete":true,"note_matches":true,"quantity_matches":true,"unsupported_claims":[],"isolated":true,"source_overlap":false,"identity_unambiguous":true,"shared_label_matches":true,"tag_matches":true,"load_matches":true,"relationship_verified":true,"observed":"nhãn/hình thực thấy","reason":"lỗi cụ thể nếu có"}]}.\n'
                    + json.dumps(requests, ensure_ascii=False)), detail=batch_detail)
                blocks = ResponseParserService.extract_json_blocks(raw)
                checks = next((b['checks'] for b in blocks if isinstance(b, dict) and isinstance(b.get('checks'), list)), [])
                for identity in batch:
                    matches = [c for c in checks if isinstance(c, dict) and str(c.get('device_id')) == identity]
                    if len(matches) != 1:
                        continue
                    check = matches[0]
                    rows[identity].pop('processing_interrupted',None)
                    source_overlap = check.get('source_overlap') is True
                    clear_identity = check.get('identity_unambiguous') is True
                    identity_checked = clear_identity if 'identity_unambiguous' in check else check.get('isolated') is True
                    rows[identity]['verified'] = all(check.get(k) is True
                        for k in ('matches', 'symbol_complete', 'label_complete')) and identity_checked
                    if rows[identity].get('evidence_kind')=='material_note':
                        rows[identity]['note_verified']=all(check.get(k) is True for k in ('note_complete','note_matches','quantity_matches'))
                        rows[identity]['verified']=rows[identity]['note_verified']
                        rows[identity]['symbol_verified']=False
                    if check.get('unsupported_claims'):
                        rows[identity]['verified'] = False
                        check['reason'] = '; '.join(map(str,check['unsupported_claims']))
                    rows[identity].update(source_overlap=source_overlap, identity_unambiguous=clear_identity)
                    device = devices[int(identity)]
                    if rows[identity].get('shared_label') is True and (check.get('shared_label_matches') is not True or not rows[identity].get('relationship_evidence')):
                        rows[identity]['verified'] = False
                    rows[identity]['tag_matches'] = check.get('tag_matches') is True
                    branch_tags = ((getattr(device,'source_observations',None) or {}).get('linked_device') or {}).get('branch_tags')
                    if (device.tag or branch_tags) and (not rows[identity].get('tag_box_2d') or check.get('tag_matches') is not True):
                        rows[identity]['verified'] = False
                    rows[identity]['load_verified'] = bool(rows[identity].get('load_box_2d') and
                        rows[identity].get('relationship_evidence') and check.get('load_matches') is True and
                        check.get('relationship_verified') is True)
                    rows[identity]['audit_observed'] = str(check.get('observed') or '')
                    rows[identity]['audit_reason'] = str(check.get('reason') or '')
                    await checkpoint.save(identity, device, rows[identity])
            except AIVisionError as exc:
                from app.services.ai.connection_pool import transient_transport_failure
                if not retry and transient_transport_failure(exc):
                    retryable_batches.append(batch)
                for identity in batch:
                    rows[identity].update(verified=False, processing_interrupted=True,
                        audit_reason='Máy chủ AI gián đoạn hoặc hết thời gian chờ khi kiểm ảnh; Agent chưa kiểm xong vị trí này.')
            finally:
                os.remove(path)

    batch_size=max(1,min(8,int(batch_size)))
    if compact_schedule:
        batch_size = min(batch_size, 5)
    batches = [identities[start:start+batch_size] for start in range(0, len(identities), batch_size)]
    total_batches = len(batches)
    tasks=[asyncio.create_task(audit_batch(b, batch_index=i, total_batches=total_batches)) for i, b in enumerate(batches)]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        raise
    if 0<len(retryable_batches)<=2:
        # Recover an isolated network interruption once, after sibling checks
        # finish. Never rerun successful batches or start waves during an outage.
        for i, batch in enumerate(retryable_batches):
            await audit_batch(batch, retry=True, batch_index=i, total_batches=len(retryable_batches))
    return {'boxes': list(rows.values()),
            'processing_interrupted':any(row.get('processing_interrupted') for row in rows.values())}
