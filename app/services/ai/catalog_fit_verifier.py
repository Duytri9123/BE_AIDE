"""Fast batched AI verification of selected catalog SKUs with non-blocking fallback."""
import asyncio
import json
import logging
from typing import Any

from app.services.ai.connection_pool import ConnectionPoolService
from app.services.ai.response_parser import ResponseParserService
from app.services.ai.vision_analyzer import VisionAnalyzerService

logger = logging.getLogger(__name__)

DEFAULT_FIT_TIMEOUT_SECONDS = 12.0


def _item_key(row: dict[str, Any]) -> tuple:
    selected = row.get('selected_product') or {}
    return (
        str(row.get('category') or '').upper().strip(),
        str(row.get('spec') or '').strip(),
        row.get('poles'),
        row.get('in_a'),
        row.get('icu_ka'),
        str(row.get('brand') or '').strip(),
        str(row.get('sku') or row.get('part_number') or '').strip(),
        str(selected.get('name') or row.get('name') or '').strip(),
    )


async def verify_catalog_selection_with_ai(
    devices: list[dict[str, Any]],
    db: Any,
    *,
    target_brand: str | None = None,
    timeout_seconds: float = DEFAULT_FIT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run one compact batched AI check to verify SKU suitability; fall back immediately on stall/rate-limit."""
    if not devices or db is None:
        return {'status': 'skipped', 'checked': 0}

    groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in devices:
        if not isinstance(row, dict):
            continue
        cat = str(row.get('category') or '').upper().strip()
        if not cat or cat in {'NOTE', 'FUNCTIONAL_BLOCK'}:
            continue
        groups.setdefault(_item_key(row), []).append(row)

    if not groups:
        return {'status': 'skipped', 'checked': 0}

    payload_items = []
    ordered_keys = list(groups.keys())[:24]
    for idx, key in enumerate(ordered_keys):
        sample = groups[key][0]
        selected = sample.get('selected_product') or {}
        payload_items.append({
            'id': idx,
            'category': sample.get('category'),
            'name': sample.get('name'),
            'spec': sample.get('spec'),
            'poles': sample.get('poles'),
            'in_a': sample.get('in_a'),
            'icu_ka': sample.get('icu_ka'),
            'connected_load': sample.get('connected_load') or '',
            'chosen_brand': sample.get('brand') or target_brand or '',
            'chosen_sku': sample.get('sku') or sample.get('part_number') or '',
            'catalog_name': selected.get('name') or '',
            'catalog_specs': selected.get('specifications') or selected.get('spec') or '',
        })

    prompt = (
        'Bạn là kỹ sư điện kiểm tra nhanh độ phù hợp của mã thiết bị đã chọn theo bảng giá với sơ đồ nguyên lý.\n'
        'Nhiệm vụ: Với từng dòng trong danh sách, đánh giá xem chosen_brand + chosen_sku (và catalog_specs nếu có) '
        'có phù hợp kỹ thuật với category, spec (số cực, dòng định mức A, dòng cắt kA) và connected_load không.\n'
        '- Nếu đã có chosen_sku và khớp thông số chính -> fit="suitable", giải thích ngắn 1 câu tiếng Việt vì sao đạt.\n'
        '- Nếu chosen_sku dùng dòng tương đương/nâng cấp hoặc thiếu vài thông số phụ (vd điện áp cuộn hút, Icu) -> fit="check_required", nêu rõ điểm cần lưu ý.\n'
        '- Nếu chosen_sku sai loại, sai số cực hoặc nhỏ hơn dòng bảo vệ yêu cầu -> fit="mismatch", nêu rõ lý do.\n'
        '- Nếu chosen_sku rỗng -> fit="unresolved", gợi ý ngắn cần tra mã loại nào theo thông số gốc.\n'
        'Không bịa mã sản phẩm mới. Chỉ trả JSON:\n'
        '{"results":[{"id":0,"fit":"suitable|check_required|mismatch|unresolved","note":"nhận xét ngắn tiếng Việt"}]}\n'
        'DANH SÁCH:\n' + json.dumps(payload_items, ensure_ascii=False, separators=(',', ':'))
    )

    try:
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
        connections = await ConnectionPoolService.get_ordered_connections(db)
        if not connections:
            return {'status': 'no_connections', 'checked': 0}
        session_factory = async_sessionmaker(bind=db.bind, expire_on_commit=False) if isinstance(db, AsyncSession) and getattr(db, 'bind', None) else None
        async with asyncio.timeout(timeout_seconds):
            if session_factory is not None:
                async with session_factory() as local_db:
                    raw, used_conn = await ConnectionPoolService.call_with_fallback(
                        db=local_db,
                        connections=[connections[0]],
                        call_fn=VisionAnalyzerService.analyze_text,
                        prompt=prompt,
                    )
            else:
                raw, used_conn = await ConnectionPoolService.call_with_fallback(
                    db=db,
                    connections=[connections[0]],
                    call_fn=VisionAnalyzerService.analyze_text,
                    prompt=prompt,
                )
    except (TimeoutError, Exception) as exc:
        logger.warning('Fast AI catalog verification skipped (%s); keeping verified pricebook matches.', type(exc).__name__)
        for row in devices:
            if isinstance(row, dict) and (row.get('sku') or row.get('part_number')) and not row.get('compatibility_note'):
                row['compatibility_note'] = 'Đã khớp thông số từ bảng giá hệ thống (AI bận/quá thời gian nên giữ kết quả bảng giá).'
        return {'status': 'fallback', 'reason': type(exc).__name__, 'checked': 0}

    blocks = [
        b for b in ResponseParserService.extract_json_blocks(raw)
        if isinstance(b, dict) and isinstance(b.get('results'), list)
    ]
    if not blocks:
        return {'status': 'unparsed', 'checked': 0}

    verdicts = {}
    for entry in blocks[0]['results']:
        if isinstance(entry, dict) and isinstance(entry.get('id'), int):
            verdicts[entry['id']] = entry

    checked_count = 0
    for idx, key in enumerate(ordered_keys):
        verdict = verdicts.get(idx)
        if not isinstance(verdict, dict):
            continue
        fit = str(verdict.get('fit') or '').strip().lower()
        note = str(verdict.get('note') or '').strip()
        if not note:
            continue
        prefix = {
            'suitable': 'Phù hợp (AI)',
            'check_required': 'Cần xác nhận (AI)',
            'mismatch': 'Chưa khớp (AI)',
            'unresolved': 'Chưa có mã (AI)',
        }.get(fit, 'Đánh giá (AI)')
        formatted = f'{prefix}: {note}'
        for row in groups[key]:
            row['compatibility_note'] = formatted
            if not row.get('technical_match_note') or 'bảng giá' in str(row.get('technical_match_note') or '').lower():
                row['technical_match_note'] = formatted
            obs = dict(row.get('source_observations') or {})
            obs['ai_catalog_check'] = {
                'fit': fit,
                'note': note,
                'model': getattr(used_conn, 'selected_model', None),
            }
            row['source_observations'] = obs
            checked_count += 1

    return {'status': 'verified', 'checked': checked_count}
