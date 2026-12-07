"""Resolve the commercial columns of a takeoff together, one maker per panel."""
import re
from collections import Counter, defaultdict

from app.core.config import settings
from app.services.ai.manufacturer_registry import canonical_brand
from app.services.ai.takeoff_pricebook import match_device, published_rows
from app.services.pricebook_library_links import load_price_options


BREAKER_TYPES = {'CB', 'MCB', 'MCCB', 'RCBO', 'RCCB', 'ELCB', 'ACB'}
CATEGORIES = {'PILOT_LIGHT': 'LIGHT', 'INDICATOR': 'LIGHT', 'LAMP': 'LIGHT',
              'PUSH_BUTTON': 'PUSHBUTTON', 'PUSH_BUTTON_ON': 'PUSHBUTTON', 'PUSH_BUTTON_OFF': 'PUSHBUTTON',
              'RUN_INDICATOR': 'LIGHT', 'FAULT_INDICATOR': 'LIGHT', 'OVERLOAD_PROTECTION': 'THERMAL_RELAY',
              'SELECTOR': 'SELECTOR_SWITCH', 'SELECTOR_SWITCH_3_POSITION': 'SELECTOR_SWITCH'}


def apply_panel_pricebook(devices, preferred_brand=None):
    entries = []
    queries = []
    for parent in devices:
        assembly = (parent.get('source_observations') or {}).get('motor_starter') or (
            parent.get('source_observations') or {}).get('assembly') or {}
        children = [*(assembly.get('components') or parent.get('assembly_components') or []),
                    *(parent.get('accompanying_accessories') or [])]
        for item in [parent, *children]:
            entries.append(item)
            queries.append({**item, 'panel_code': parent.get('panel_code')})
    for item, patch in zip(entries, panel_pricebook_selections(queries, preferred_brand)):
        item.update(patch)
    return devices


def panel_pricebook_selections(devices, preferred_brand=None, rows=None):
    """Return ordered commercial patches, without copying drawing data or evidence images."""
    by_category = defaultdict(lambda: defaultdict(list))
    for row in published_rows() if rows is None else rows:
        if (row.get('source_kind') != 'supplier_pricebook' and not str(row['id']).startswith('published:')):
            continue
        if not row.get('sku') or not row.get('brand') or not isinstance(row.get('price'), (float, int)) or row['price'] <= 0:
            continue
        if (row.get('specifications') or {}).get('Phạm vi giá'):
            continue
        by_category[row['category']][canonical_brand(row['brand'])].append(row)
    price_options = load_price_options()
    groups = defaultdict(list)
    for index, device in enumerate(devices):
        groups[device.get('panel_code') or ''].append(index)

    result = [None] * len(devices)
    for indices in groups.values():
        coverage, chosen_brands = Counter(), Counter()
        options = {}
        panel_makers = set()
        for index in indices:
            d = devices[index]
            kind = str(d.get('category') or '').upper()
            kind = CATEGORIES.get(kind, kind)
            spec = str(d.get('spec') or '')
            source = d.get('selection_source')
            code = d.get('part_number') or d.get('sku') or ''
            recorded_brand = canonical_brand(d.get('brand') or d.get('detected_brand'))
            if source in {'approved_quotation', 'user_selected', 'user_request'} and recorded_brand:
                chosen_brands[recorded_brand] += 1
            has_current = d.get('in_a') or re.search(r'(?<![\w./])\d+(?:[.,]\d+)?\s*A(?:T\b|\b)', spec, re.I)
            has_poles = d.get('poles') or re.search(r'(?<!\w)[1-4]\s*P\b', spec, re.I)
            rated = bool(has_poles and has_current) if kind in BREAKER_TYPES else bool(has_current) if kind == 'FUSE' else False
            buckets = by_category[kind]
            if kind == 'CB':
                buckets = defaultdict(list)
                for category in BREAKER_TYPES:
                    for maker, products in by_category[category].items():
                        buckets[maker].extend(products)
            panel_makers.update(buckets)
            options[index] = {}
            for maker, products in buckets.items():
                if preferred_brand and maker != canonical_brand(preferred_brand):
                    continue
                query = {**d, 'category': kind, 'brand': maker, 'detected_brand': '',
                         'selected_product': None, 'sku': '', 'part_number': ''}
                candidates = []
                if code and maker == recorded_brand:
                    exact_rows = [r for r in products if r['sku'].casefold() == str(code).casefold()]
                    selected_id = (d.get('selected_product') or {}).get('price_row_id')
                    if selected_id and source in {'approved_quotation', 'user_selected'}:
                        query.update(selected_product={'price_row_id': selected_id}, selection_source='user_selected')
                    candidates = match_device({**query, 'part_number': code}, exact_rows, price_options=price_options)['candidates']
                if rated or kind == 'LIGHT' or (kind not in BREAKER_TYPES | {'FUSE'} and spec.strip()):
                    variants = match_device({**query, 'selected_product': None}, products, price_options=price_options)['candidates']
                    existing = {c['price_row_id'] for c in candidates}
                    candidates.extend(c for c in variants if c['price_row_id'] not in existing)
                if candidates:
                    options[index][maker] = candidates
                    coverage[maker] += 1
        locked = canonical_brand(preferred_brand) or (chosen_brands.most_common(1)[0][0] if chosen_brands else '')
        default = canonical_brand(settings.DEFAULT_BRAND)
        maker = locked or max(sorted(coverage), key=lambda b: (coverage[b], b == default), default='')
        for index in indices:
            d = devices[index]
            candidates = options[index].get(maker, [])
            first = candidates[0] if candidates else None
            kind = CATEGORIES.get(str(d.get('category') or '').upper(), str(d.get('category') or '').upper())
            # A bank of coloured lamps or an unspecified accessory may have multiple
            # ordering variants. Keep the variants available for an explicit choice.
            recorded = bool(first and canonical_brand(d.get('brand')) == maker
                            and first['sku'] == (d.get('part_number') or d.get('sku')))
            manual_clear = d.get('selection_source') == 'user_selected' and not d.get('part_number')
            selected = first if not manual_clear and (recorded or kind in BREAKER_TYPES | {'FUSE'} or len(candidates) == 1) else None
            if not selected:
                for candidate in candidates:
                    candidate['auto_selectable'] = False
            note = ('Mã từ bảng giá hệ thống.' if selected else 'Chọn biến thể trong bảng giá.'
                    if candidates else 'Chưa có mã cùng hãng khớp thông số trong bảng giá.')
            code = selected['sku'] if selected else ''
            price = selected['price'] if selected else None
            result[index] = dict(
                brand=maker, part_number=code, sku=code, price=price, unit_price=price,
                selected_product=selected, catalog_candidates={maker: candidates} if candidates else {},
                catalog_matches={}, technical_match_note=note,
                selection_source=(d.get('selection_source') if recorded and d.get('selection_source') in
                                  {'approved_quotation', 'user_selected'} else 'user_request' if locked else 'panel_pricebook'),
                pricebook_match={'scope': 'panel_pricebook', 'brand': maker, 'available_brands': sorted(panel_makers),
                                 'status': 'matched' if selected else 'needs_selection' if candidates else 'not_found',
                                 'price_row_id': selected['price_row_id'] if selected else None, 'row': selected, 'note': note},
            )
    return result
