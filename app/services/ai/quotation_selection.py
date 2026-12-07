"""Select commercial products independently of the recorded drawing identity."""
from collections import Counter
from copy import deepcopy
import re

from app.core.config import settings
from app.services.ai.manufacturer_registry import canonical_brand
from app.services.ai.takeoff_pricebook import _values, match_device, published_rows
from app.services.library_review_scope import MAIN_DEVICE_TYPES

_IGNORED_BRANDS = {
    '', 'asian', 'asia', 'oem', '-', '---', 'chưa xác định', 'chua xac dinh',
    'đang đối chiếu...', 'chọn hãng', 'chon hang', 'ngoài catalog', 'ngoai catalog',
}

_ACCESSORY_CATEGORY_MAP = {
    'FUSE': 'FUSE',
    'FUSE_HOLDER': 'FUSE_HOLDER',
    'LIGHT': 'LIGHT',
    'PILOT_LIGHT': 'LIGHT',
    'INDICATOR': 'LIGHT',
    'LAMP': 'LIGHT',
    'PUSHBUTTON': 'PUSHBUTTON',
    'PUSH_BUTTON': 'PUSHBUTTON',
    'PUSH_BUTTON_ON': 'PUSHBUTTON',
    'PUSH_BUTTON_OFF': 'PUSHBUTTON',
    'BUTTON': 'PUSHBUTTON',
    'SELECTOR': 'SELECTOR_SWITCH',
    'SELECTOR_SWITCH': 'SELECTOR_SWITCH',
}


def _is_real_brand(value) -> bool:
    return bool(value and str(value).strip().casefold() not in _IGNORED_BRANDS)


def _norm_switchgear_cat(cat) -> str:
    return str(cat or '').strip().upper().replace(' ', '_')


def _row_rating_sort_key(row, req_in_a=None, req_icu=None):
    price = row.get('price')
    has_price = 0 if isinstance(price, (int, float)) else 1
    icus = _values(row, 'icu')
    min_icu = min(icus) if icus else 9999.0
    icu_penalty = 0.0
    if req_icu is not None and icus:
        icu_penalty = max(0.0, min_icu - float(req_icu))
    currents = _values(row, 'current')
    in_penalty = 0.0
    if req_in_a is not None and currents:
        matching = [abs(c - float(req_in_a)) for c in currents]
        in_penalty = min(matching) if matching else 9999.0
    in_catalog = 0 if (row.get('equipment_catalog_id') or row.get('has_cad')) else 1
    return (in_penalty, has_price, icu_penalty, in_catalog, float(price) if has_price == 0 else float('inf'), min_icu)


def _replace_spec_amps(spec: str, new_amps: float) -> str:
    new_lbl = f'{new_amps:g}A'
    if spec and re.search(r'(?<![\w./])\d+(?:[.,]\d+)?\s*A(?!F\b)(?:T\b|\b)', spec, re.I):
        return re.sub(r'(?<![\w./])\d+(?:[.,]\d+)?\s*A(?!F\b)(?:T\b|\b)', new_lbl, spec, count=1, flags=re.I)
    return f'{spec} {new_lbl}'.strip() if spec else new_lbl


def replacement_candidates(device, rows, brand_label=None):
    """Offer an electrically safe catalog variant when the exact rating is missing for the maker."""
    kind = _norm_switchgear_cat(device.get('category'))
    spec = str(device.get('spec') or '')

    # Keep the dedicated MCB 30A -> 32A rule first with exact curve matching.
    if kind == 'MCB' and device.get('in_a') == 30 and device.get('poles') and device.get('icu_ka'):
        proposed_spec = re.sub(r'(?<![\w./])30\s*A\b', '32A', spec, count=1, flags=re.I)
        if proposed_spec and proposed_spec != spec:
            pole_config = re.search(r'([1-4])\s*P\s*\+\s*N', spec, re.I)
            curve = re.search(r'\b(?:curve|courbe|đặc tuyến)\s*([BCD])\b', spec, re.I)
            filtered = [row for row in rows if row.get('category') == 'MCB'
                        and _values(row, 'current') == [32]
                        and min(_values(row, 'icu'), default=0) == device['icu_ka']
                        and (not curve or re.search(rf'\b{curve[1]}(?:32\b|\b)', ' '.join(
                            [str(row.get('item_name') or ''), *map(str, (row.get('specifications') or {}).values())]), re.I))]
            trial = {**device, 'spec': proposed_spec, 'in_a': 32, 'part_number': '', 'sku': '',
                     'pole_configuration': device.get('pole_configuration') or (f'{pole_config[1]}P+N' if pole_config else None),
                     'selected_product': None}
            mcb32 = [{**row, 'proposed_spec': proposed_spec, 'proposed_in_a': 32.0,
                      'auto_selectable': False, 'match_kind': 'conditional_alternative',
                      'requires_confirmation': True,
                      'reason': 'Đề xuất 30A => 32A. Cần xác nhận dây dẫn, tải và phối hợp bảo vệ.'}
                     for row in match_device(trial, filtered)['candidates']]
            if mcb32:
                return mcb32

    req_in = device.get('in_a')
    if kind not in MAIN_DEVICE_TYPES or req_in is None:
        return []
    try:
        req_in_val = float(req_in)
    except (TypeError, ValueError):
        return []

    req_poles = device.get('poles')
    req_icu = device.get('icu_ka')
    adapted = []
    for row in rows:
        if _norm_switchgear_cat(row.get('category')) != kind:
            continue
        row_poles = _values(row, 'poles')
        if req_poles is not None and row_poles and float(req_poles) not in row_poles:
            continue
        row_icus = _values(row, 'icu')
        if req_icu is not None and row_icus and max(row_icus) < float(req_icu):
            continue
        currents = [c for c in _values(row, 'current') if c >= req_in_val]
        if not currents:
            continue
        target_in = min(currents)
        delta = target_in - req_in_val
        price = row.get('price')
        has_price = 0 if isinstance(price, (int, float)) else 1
        min_icu = min([ic for ic in row_icus if (req_icu is None or ic >= float(req_icu))], default=9999.0)
        adapted.append((delta, has_price, min_icu, float(price) if has_price == 0 else float('inf'), target_in, row))

    adapted.sort(key=lambda item: item[:4])
    maker = brand_label or (adapted[0][5].get('brand') if adapted else None) or ''
    results = []
    for _, _, _, _, target_in, row in adapted[:8]:
        proposed_spec = _replace_spec_amps(spec, target_in)
        note = (
            f'Hãng {maker} không có mã {req_in_val:g}A phù hợp; chuyển sang dòng {target_in:g}A ({row["sku"]}) '
            f'để đồng bộ hãng. Cần xác nhận phối hợp dây dẫn và bảo vệ.'
            if abs(target_in - req_in_val) > 1e-6 else
            f'Chuyển sang mã {row["sku"]} ({target_in:g}A) để đồng bộ hãng {maker}.'
        )
        results.append({
            **row,
            'proposed_spec': proposed_spec,
            'proposed_in_a': target_in,
            'auto_selectable': True,
            'match_kind': 'conditional_alternative',
            'requires_confirmation': abs(target_in - req_in_val) > 1e-6,
            'reason': note,
        })
    return results


def _dominant_switchgear_brand(devices, rows):
    catalog_brands = {canonical_brand(r.get('brand')) for r in rows if _is_real_brand(r.get('brand'))}
    counts = Counter()
    for d in devices:
        if not isinstance(d, dict):
            continue
        if _norm_switchgear_cat(d.get('category')) not in MAIN_DEVICE_TYPES:
            continue
        raw = d.get('brand') or d.get('detected_brand')
        if not _is_real_brand(raw):
            continue
        cb = canonical_brand(raw)
        if cb in catalog_brands:
            counts[cb] += 1
    if counts:
        return counts.most_common(1)[0][0]
    return canonical_brand(settings.DEFAULT_BRAND)


def _choose_shared_accessory_brand(devices, rows):
    """Select one catalog brand covering as many control accessory categories (fuse, light, pushbutton, selector) as possible."""
    samples = {}
    existing_counts = Counter()
    acc_rows_by_brand = {}

    def _scan(item):
        cat = _norm_switchgear_cat(item.get('category'))
        canon_cat = _ACCESSORY_CATEGORY_MAP.get(cat)
        if not canon_cat:
            return
        if item.get('selection_source') not in {'approved_quotation', 'user_selected'}:
            samples.setdefault(canon_cat, {**item, 'category': canon_cat})
        raw_b = item.get('brand')
        if _is_real_brand(raw_b):
            existing_counts[canonical_brand(raw_b)] += 1

    for d in devices:
        if not isinstance(d, dict):
            continue
        _scan(d)
        ms = (d.get('source_observations') or {}).get('motor_starter') or {}
        for comp in ms.get('components') or []:
            if isinstance(comp, dict):
                _scan(comp)

    if not samples:
        return None, {}

    for row in rows:
        rc = _norm_switchgear_cat(row.get('category'))
        if rc in _ACCESSORY_CATEGORY_MAP.values() and _is_real_brand(row.get('brand')):
            acc_rows_by_brand.setdefault(canonical_brand(row.get('brand')), []).append(row)

    best_score = None
    best_brand = None
    for b, b_rows in sorted(acc_rows_by_brand.items()):
        matched_cats = 0
        priced_cats = 0
        for canon_cat, sample in samples.items():
            trial = {**sample, 'brand': b, 'part_number': '', 'sku': '', 'selected_product': None}
            m = match_device(trial, b_rows)
            cands = m.get('candidates') or []
            if cands:
                matched_cats += 1
                if any(isinstance(c.get('price'), (int, float)) for c in cands):
                    priced_cats += 1
        if matched_cats == 0:
            continue
        score = (matched_cats, priced_cats, existing_counts.get(b, 0))
        if best_score is None or score > best_score:
            best_score = score
            best_brand = b

    if not best_brand:
        return None, {}
    return best_brand, {canonical_cat: cands for canonical_cat in samples for cands in [None]}


def _sync_accessory_item(item, acc_brand, acc_brand_rows):
    cat = _norm_switchgear_cat(item.get('category'))
    canon_cat = _ACCESSORY_CATEGORY_MAP.get(cat)
    if not canon_cat:
        return False
    has_valid_sku = bool(item.get('part_number') or item.get('sku')) and isinstance(item.get('price') or item.get('unit_price'), (int, float))
    if item.get('selection_source') == 'approved_quotation' or (
            item.get('selection_source') == 'user_selected' and _is_real_brand(item.get('brand')) and has_valid_sku):
        return False
    trial = {**item, 'category': canon_cat, 'brand': acc_brand, 'part_number': '', 'sku': '', 'selected_product': None}
    match = match_device(trial, acc_brand_rows)
    cands = sorted(
        match.get('candidates') or [],
        key=lambda r: (0 if isinstance(r.get('price'), (int, float)) else 1, float(r.get('price') or float('inf'))),
    )
    if not cands:
        return False
    chosen = cands[0]
    orig = item.get('brand'), item.get('part_number') or item.get('sku')
    item.update(
        brand=acc_brand,
        detected_brand='',
        part_number=chosen['sku'],
        sku=chosen['sku'],
        selected_product=chosen,
        unit_price=chosen.get('price'),
        price=chosen.get('price'),
        pricebook_match=match,
        catalog_candidates={acc_brand: cands},
        selection_source='unified_accessory_brand',
    )
    return (acc_brand, chosen['sku']) != orig


def select_quotation_devices(devices, preferred_brand=None, rows=None):
    """Use one maker for main switchgear from incoming to outgoing, and one shared maker for control accessories.

    Explicit approved selections survive. When an exact rating is missing for the
    switchgear maker (e.g. LS), select an electrically safe adapted rating from the
    same maker to keep switchgear synchronized.
    """
    rows = published_rows() if rows is None else rows
    brand = preferred_brand
    explicit_brand = bool(brand and str(brand).strip().casefold() not in
                          {'theo thiết kế', 'theo thiet ke', 'gốc', 'all', 'auto', 'default'})
    if not explicit_brand:
        brand = _dominant_switchgear_brand(devices, rows)
    else:
        brand = canonical_brand(brand)
    maker_rows = [row for row in rows if canonical_brand(row.get('brand')) == brand]
    result = deepcopy(devices)
    for device in result:
        kind = _norm_switchgear_cat(device.get('category'))
        if kind not in MAIN_DEVICE_TYPES:
            continue
        same_brand = canonical_brand(device.get('brand') or device.get('detected_brand') or '') == brand
        has_chosen = bool(device.get('part_number') or device.get('sku')) and bool(device.get('selected_product'))
        if device.get('selection_source') == 'approved_quotation' or (
                device.get('selection_source') == 'user_selected' and ((same_brand and has_chosen) or not explicit_brand)):
            continue
        original = {key: device.get(key) for key in ('brand', 'detected_brand', 'part_number', 'spec', 'in_a')}
        observations = device.setdefault('source_observations', {}) or {}
        device['source_observations'] = observations
        observations.setdefault('quotation_source_identity', original)
        observations.pop('quotation_replacement', None)
        for key, pattern in (
            ('poles', r'(?<!\w)([1-4])\s*P\b'),
            ('in_a', r'(?<![\w./])(\d+(?:[.,]\d+)?)\s*A(?!F\b)(?:T\b|\b)'),
            ('icu_ka', r'(?<![\w.])(\d+(?:[.,]\d+)?)\s*k\s*A\b'),
        ):
            if device.get(key) is None:
                src_text = f"{device.get('spec') or ''} {device.get('name') or ''}".strip()
                if value := re.search(pattern, src_text, re.I):
                    device[key] = float(value[1].replace(',', '.'))
        device.update(brand=brand, detected_brand='', selection_source='default_brand', selected_product=None,
                      pricebook_match=None, unit_price=None, price=None)
        if not same_brand:
            device.update(part_number='', sku='', catalog_matches={})
        match = match_device(device, maker_rows)
        if not match['candidates'] and (device.get('part_number') or device.get('sku')):
            # Search equivalent products of the same maker using circuit ratings.
            device['part_number'] = ''
            device['sku'] = ''
            match = match_device(device, maker_rows)
        candidates = sorted(
            match['candidates'],
            key=lambda r: _row_rating_sort_key(r, device.get('in_a'), device.get('icu_ka')),
        )
        adaptive_used = False
        if not candidates:
            adaptive = replacement_candidates(device, maker_rows, brand_label=brand)
            if adaptive:
                observations['quotation_replacement'] = adaptive[0]
                candidates = adaptive
                adaptive_used = True
        device['catalog_candidates'] = {brand: candidates} if candidates else {}
        device['pricebook_match'] = match
        if kind in {'CB', 'MCB', 'MCCB', 'ACB', 'RCBO', 'RCCB'} and not all(
                device.get(key) for key in ('poles', 'in_a')):
            continue
        for candidate in candidates:
            if adaptive_used and candidate.get('proposed_in_a') is not None:
                device.update(
                    in_a=candidate['proposed_in_a'],
                    spec=candidate['proposed_spec'],
                    reason=candidate.get('reason') or device.get('reason'),
                )
            trial = {**device, 'part_number': candidate['sku']}
            verified = match_device(trial, maker_rows)
            chosen_row = (verified['row'] if verified['status'] == 'matched'
                          else (verified['candidates'][0] if verified['candidates'] else candidate))
            if not chosen_row:
                continue
            device.update(part_number=chosen_row['sku'], sku=chosen_row['sku'],
                          selected_product=candidate if adaptive_used else chosen_row,
                          unit_price=chosen_row.get('price'),
                          price=chosen_row.get('price'),
                          pricebook_match=verified, selection_source='default_brand')
            break

    # Unify control accessories (fuse, fuse holder, pilot lights, pushbuttons, selector switches) under one shared catalog brand.
    acc_brand, _ = _choose_shared_accessory_brand(result, rows)
    if acc_brand:
        acc_brand_rows = [
            r for r in rows
            if canonical_brand(r.get('brand')) == acc_brand
            and _norm_switchgear_cat(r.get('category')) in set(_ACCESSORY_CATEGORY_MAP.values())
        ]
        for device in result:
            if not isinstance(device, dict):
                continue
            _sync_accessory_item(device, acc_brand, acc_brand_rows)
            ms = (device.get('source_observations') or {}).get('motor_starter') or {}
            for comp in ms.get('components') or []:
                if isinstance(comp, dict):
                    _sync_accessory_item(comp, acc_brand, acc_brand_rows)
    return result
