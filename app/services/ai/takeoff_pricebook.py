"""Link takeoff devices to published price rows, independently of CAD approval."""
import hashlib
import re
from functools import lru_cache
from pathlib import Path
from app.services.ai.manufacturer_registry import canonical_brand
from app.services.device_catalog_browser import build_catalog_page, load_supplier_items
from app.services.ai.device_price_resolver import CustomPriceStore, CUSTOM_PRICES_PATH
from app.services.pricebook_library_links import load_links, load_price_options


def public_id(row):
    return hashlib.sha256(row['id'].encode()).hexdigest()[:24]


@lru_cache(maxsize=1)
def _published_rows(revision):
    return build_catalog_page([], CustomPriceStore.list_all(), supplier_items=load_supplier_items(),
                              library_links=load_links(), limit=100000)['items']


def published_rows():
    root = Path(__file__).resolve().parents[2] / 'data'
    files = [root / name for name in ('supplier_pricebooks.json',
                                     'pricebook_library_links.json', 'library_price_options.json','pricebook_authorities.json')]+[Path(CUSTOM_PRICES_PATH)]
    revision = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files if p.is_file())
    return _published_rows(revision)


def _norm(value):
    return re.sub(r'\s+', ' ', str(value or '').strip()).upper()


def _values(row, field):
    spec = row.get('specifications') or {}
    keys = {'poles':('Số cực', 'Poles', 'so_cuc', 'Số pha'),
            'current':('In (A)', 'In', 'Dòng định mức (A)', 'Dòng định mức', 'Rated current (A)', 'Dòng định mức / dải dòng (A)', 'Dải dòng (A)'),
            'icu':('Icu(KA)', 'Icu (kA)', 'Icu (KA)', 'Icn(KA)', 'Icn (kA)', 'Icn', 'Inc(KA)', 'Khả năng cắt và điện áp', 'Khả năng cắt danh mục tại 230 V AC (kA)', 'Khả năng cắt danh mục tại 400 V AC (kA)', 'Khả năng cắt')}[field]
    text = ' '.join(str(spec.get(k) or '') for k in keys)
    if field == 'poles':
        text += ' ' + str(row.get('item_name') or '') + ' ' + str(row.get('group') or '')
        vals = [float(v) for v in re.findall(r'(?<!\w)(\d+)\s*(?:P|POLES?)\b', text, re.I)]
        if re.search(r'1\s*P\s*\+\s*N', text, re.I):
            vals.extend([1.0, 2.0])
        elif re.search(r'3\s*P\s*\+\s*N', text, re.I):
            vals.extend([3.0, 4.0])
        return list(dict.fromkeys(vals))
    if field == 'current':
        text = re.sub(r'\([^)]*\)', '', text)
        # Published frame rows list discrete ratings as "160,200,250" or
        # "500,630". Keep true decimal-comma ratings such as 0,5 and 6,3.
        def rating_list(match):
            tokens = match.group(0).split(',')
            if len(tokens) > 2 or all(float(token) >= 10 for token in tokens):
                return ' '.join(tokens)
            return match.group(0)
        text = re.sub(r'\d+(?:,\d+)+', rating_list, text)
    if field == 'current' and not text.strip():
        # A suffix such as DIN310-230A is an ordering/voltage variant, not In.
        return [float(v.replace(',', '.')) for v in re.findall(r'(?<![\w-])(\d+(?:[.,]\d+)?)\s*A\b',str(row.get('item_name') or ''),re.I)]
    if field == 'icu':
        return [float(v.replace(',', '.')) for v in re.findall(r'(\d+(?:[.,]\d+)?)\s*kA', text,re.I)] or ([float(text)] if re.fullmatch(r'\s*\d+(?:\.\d+)?\s*',text) else [])
    return [float(v.replace(',', '.')) for v in re.findall(r'\d+(?:[.,]\d+)?', text)]


GENERIC_DESIGNATIONS = {
    'MCCB', 'MCB', 'ACB', 'RCBO', 'RCCB', 'ELCB', 'CB', 'THIẾT BỊ', 'THIET BI', '—', '-', '---',
    'APTOMAT', 'CẦU DAO', 'CAU DAO', 'AT TEP', 'AT KHOI'
}


def _resolve_sqlite_db_path():
    from app.core.config import settings
    url = str(getattr(settings, 'DATABASE_URL', '') or '')
    if 'sqlite' not in url.lower() or '///' not in url:
        return None
    raw = url.split('///', 1)[-1]
    p = Path(raw)
    if not p.is_absolute():
        p = Path(__file__).resolve().parents[3] / p
    return p if p.is_file() else None


@lru_cache(maxsize=1)
def _db_catalog_brands(revision, db_path_str):
    import sqlite3
    if not db_path_str:
        return frozenset()
    try:
        conn = sqlite3.connect(f'file:{db_path_str}?mode=ro', uri=True)
        names = [row[0] for row in conn.execute('SELECT name FROM brands').fetchall() if row and row[0]]
        conn.close()
    except Exception:
        return frozenset()
    result = set()
    for name in names:
        cleaned = re.sub(r'\s*\([^)]*\)\s*', ' ', str(name)).strip()
        if not cleaned or 'chưa xác định' in cleaned.casefold():
            continue
        result.add(canonical_brand(cleaned).casefold())
        result.add(cleaned.casefold())
    return frozenset(result)


def is_db_catalog_brand(brand) -> bool:
    """Return True when the brand is registered in the dynamic database brands catalog."""
    if not brand:
        return False
    db_path = _resolve_sqlite_db_path()
    revision = (db_path.stat().st_mtime_ns, db_path.stat().st_size) if db_path else (0, 0)
    catalog_brands = _db_catalog_brands(revision, str(db_path) if db_path else '')
    canon = canonical_brand(brand)
    return canon.casefold() in catalog_brands or str(brand).strip().casefold() in catalog_brands


def is_generic_code(c: str) -> bool:
    cl = re.sub(r'[\s_-]+', '', str(c or '')).upper()
    if cl in GENERIC_DESIGNATIONS:
        return True
    if re.fullmatch(r'(?:RCBO|RCCB|MCB|MCCB|ACB|ELCB|SPD|CB|AT|APTOMAT|CONTACTOR|RELAY)(?:[1-4]P(?:\+N)?|[1-4]PHA|[1-4]CUC)?(?:\d+(?:\.\d+)?A)?(?:\d+KA)?(?:\d+MA)?', cl):
        return True
    return False


def match_device(device, rows, *, candidate_limit=30, price_options=None):
    device = dict(device)
    source_spec = str(device.get('spec') or '')
    for field, pattern in [('poles', r'(?<!\w)([1-4])\s*P\b'),
                           ('icu_ka', r'(?<![\w.])(\d+(?:[.,]\d+)?)\s*k\s*A\b')]:
        if device.get(field) is None and (match := re.search(pattern, source_spec, re.I)):
            device[field] = float(match[1].replace(',', '.'))
    if device.get('in_a') is None and str(device.get('category')).upper() != 'CT':
        if match := re.search(r'(?<![\w./])(\d+(?:[.,]\d+)?)\s*A(?:T\b|\b)', source_spec, re.I):
            device['in_a'] = float(match[1].replace(',', '.'))
    brand = str(device.get('brand') or device.get('detected_brand') or device.get('origin') or '').strip()
    from app.services.library_review_scope import preferred_brand_for_device
    brand = preferred_brand_for_device(device, brand) or ''
    known_brand = brand.casefold() not in {'', 'asian', 'asia', 'oem', '-', '---', 'chưa xác định'}
    code = _norm(device.get('part_number') or device.get('sku'))
    raw_subs = [c.strip() for c in code.split('/') if c.strip()] if '/' in code else ([code] if code else [])
    sub_codes = [c for c in raw_subs if not is_generic_code(c)]
    category = _norm(device.get('category'))
    cat_upper = category.upper()
    if any(k in cat_upper for k in ('RCBO', 'CHỐNG RÒ', 'CHONG RO', 'CHỐNG DÒ', 'CHONG DO', 'CHỐNG GIẬT', 'CHONG GIAT')):
        category = 'RCBO'
    elif any(k in cat_upper for k in ('MCB', 'TÉP', 'TEP')):
        category = 'MCB'
    elif any(k in cat_upper for k in ('MCCB', 'KHỐI', 'KHOI')):
        category = 'MCCB'
    elif any(k in cat_upper for k in ('ACB', 'KHÔNG KHÍ', 'KHONG KHI')):
        category = 'ACB'
    elif any(k in cat_upper for k in ('CONTACTOR', 'KHỞI ĐỘNG TỪ', 'KHOI DONG TU')):
        category = 'CONTACTOR'
    elif any(k in cat_upper for k in ('THERMAL', 'RƠ LE NHIỆT', 'RO LE NHIET', 'RELAY NHIET')):
        category = 'THERMAL_RELAY'

    if category == 'RCBO':
        kinds = {'RCBO', 'ELCB', 'RCCB'}
    elif category == 'ELCB':
        kinds = {'ELCB', 'RCBO', 'RCCB'}
    elif category == 'RCCB':
        kinds = {'RCCB', 'RCBO', 'ELCB'}
    elif category in {'CB', 'APTOMAT'}:
        kinds = {'MCB', 'MCCB', 'ACB', 'RCBO', 'RCCB', 'ELCB'}
    else:
        kinds = {category}
    selected = device.get('selected_product') or {}
    selected_id = selected.get('price_row_id') if device.get('selection_source')=='user_selected' else None
    matches = []
    for row in rows:
        if row.get('category') not in kinds or (known_brand and canonical_brand(row['brand']) != canonical_brand(brand)):
            continue
        label, sku = _norm(row.get('item_name')), _norm(row.get('sku'))
        exact = bool(sub_codes and any(c in {label, sku} for c in sub_codes))
        model_match = bool(sub_codes and any(re.match(re.escape(c)+r'(?=\s|$)', label) for c in sub_codes))
        row_family = (row.get('specifications') or {}).get('Họ thiết bị')
        # Reviewed ABB pricebooks distinguish the CAD frame (A1/A2/A3)
        # from ordering series (A1A/A1B/A1C/A1N). Frame matches are choices,
        # never an automatically approved order code.
        family_match = bool(known_brand and canonical_brand(brand) == 'ABB'
                            and any(c == row_family for c in sub_codes)
                            and ((category == 'MCCB' and any(c in {'A1', 'A2', 'A3'} for c in sub_codes)
                                  and any(re.match(re.escape(c)+r'[A-Z](?=\s|$)', label) for c in sub_codes))
                                 or (category == 'MCB' and any(c in {'S200', 'SH200'} for c in sub_codes)
                                     and re.match(r'(?:SH|S)20[1-4][LM]?-C\d+\b', label))))
        family_match = family_match or bool(known_brand and canonical_brand(brand)=='ABB'
            and category=='MCCB' and any(c in {'XT1','XT2','XT3','XT4'} for c in sub_codes)
            and any(c == row_family for c in sub_codes)
            and any(re.match(re.escape(c)+r'[BCNSHL](?=\s|$)',label) for c in sub_codes))
        body_match = bool(known_brand and canonical_brand(brand) == 'ABB'
                          and category == 'CONTACTOR'
                          and any(re.fullmatch(r'AX\d+-\d+-\d+', c) for c in sub_codes)
                          and any(c == (row.get('specifications') or {}).get('Mã thân') for c in sub_codes)
                          and any(re.match(re.escape(c)+r'-\d+(?=\s|$)', label) for c in sub_codes))
        body_match = body_match or bool(known_brand and canonical_brand(brand)=='Schneider Electric'
            and category=='CONTACTOR' and any(re.fullmatch(r'LC1D(?:09|12|18|25|32|38|098|128)',c) for c in sub_codes)
            and any(c == (row.get('specifications') or {}).get('Mã thân') for c in sub_codes)
            and any(sku == c+'B7' for c in sub_codes))
        reviewed_family_match = bool(known_brand
            and any(c == row_family for c in sub_codes)
            and ((canonical_brand(brand) == 'Shihlin' and category == 'MCCB'
                  and any(re.fullmatch(r'BM\d+', c) for c in sub_codes) and any(re.match(re.escape(c)+r'-[A-Z]', label) for c in sub_codes))
                 or (canonical_brand(brand) == 'ABB' and category == 'THERMAL_RELAY'
                     and any(re.fullmatch(r'TA\d+DU',c) for c in sub_codes) and any(re.match(re.escape(c)+r'-[\d.]',label) for c in sub_codes))
                 or (canonical_brand(brand) == 'CHINT' and category == 'PUSHBUTTON'
                     and 'NP2' in sub_codes and re.match(r'NP2-EA\d+(?=\s|$)',label))
                 or (canonical_brand(brand) == 'Schneider Electric' and category == 'MCB'
                     and 'IC60' in sub_codes and re.match(r'IC60N(?=\s|$)',label))
                 or (canonical_brand(brand)=='Schneider Electric' and category=='MCB'
                     and 'C120' in sub_codes and re.match(r'C120[NH](?=\s|$)',label))
                 or (canonical_brand(brand)=='Schneider Electric' and category=='MCCB'
                     and any(re.fullmatch(r'CVS(?:100|160|250|400|630)',c) for c in sub_codes)
                     and any(re.match(re.escape(c)+r'[BFN](?=\s|$)',label) for c in sub_codes))
                 or (canonical_brand(brand) == 'LS Electric' and category == 'MCCB'
                     and any(re.fullmatch(r'(?:TD|TS)(?:100|160|250|400|630|800|1000|1250|1600)',c) for c in sub_codes)
                     and any(re.match(re.escape(c)+r'[NHL](?=\s|$)',label) for c in sub_codes))
                 or (canonical_brand(brand) == 'Schneider Electric' and category == 'MCCB'
                     and any(re.fullmatch(r'EZC(?:100|250|400)',c) for c in sub_codes)
                     and any(re.fullmatch(re.escape(c)+r'[BFHN][1-4]\d{3}N?',sku) for c in sub_codes))
                 or (canonical_brand(brand) == 'Mikro' and category in {'PHASE_RELAY', 'VOLTAGE_RELAY', 'POWER_FACTOR_CONTROLLER'}
                     and any(re.fullmatch(r'(?:MX|PFR)\d+[A-Z]*', c) for c in sub_codes) and any(re.match(re.escape(c)+r'-', label) for c in sub_codes))
                 or (canonical_brand(brand)=='Mikro' and category=='EARTH_LEAKAGE_RELAY'
                     and 'DIN310' in sub_codes and sku=='DIN310-230A')))
        if selected_id:
            if public_id(row) != selected_id or not exact:
                continue
        elif sub_codes and not (exact or model_match or family_match or body_match or reviewed_family_match):
            continue
        current_range = re.fullmatch(r'(\d+(?:\.\d+)?)–(\d+(?:\.\d+)?)',
                                    str((row.get('specifications') or {}).get('Dải chỉnh định (A)') or '')) if category == 'THERMAL_RELAY' else None
        current = device.get('in_a') if category != 'CT' else None
        if current and current_range and not (float(current_range[1]) <= float(current) <= float(current_range[2])):
            continue
        if any(value and (not _values(row,field) or not any(abs(float(value)-v)<0.001 for v in _values(row,field)))
               for field,value in [('poles',device.get('poles')),('current',None if current_range else current)]):
            continue
        source_spec = str(device.get('spec') or '')
        ct_ratio_verified = False
        if category == 'CT':
            source_text = ' '.join(str(device.get(k) or '') for k in ('name','spec','part_number','sku'))
            offered_text = ' '.join([label,sku,*[str(v) for v in (row.get('specifications') or {}).values()]])
            residual = bool(re.search(r'\bZCT|ZERO[ -]SEQUENCE|CORE[ -]BALANCE|THỨ TỰ KHÔNG',source_text,re.I))
            offered_residual = bool(re.search(r'\bZCT|ZERO[ -]SEQUENCE|CORE[ -]BALANCE|THỨ TỰ KHÔNG',offered_text,re.I))
            if residual != offered_residual:continue
            pattern = r'(?<![\w.])(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)\s*A?'
            wanted = re.search(pattern,source_spec,re.I)
            ratios = {(float(a.replace(',','.')),float(b.replace(',','.'))) for a,b in re.findall(pattern,offered_text,re.I)}
            if wanted:
                ct_ratio_verified = (float(wanted[1].replace(',','.')),float(wanted[2].replace(',','.'))) in ratios
                if not ct_ratio_verified:continue
            elif not residual:
                # A body code cannot establish the required metering ratio.
                ct_ratio_verified = False
        row_text = ' '.join([label,sku,*[str(v) for v in (row.get('specifications') or {}).values()]])
        if device.get('pole_configuration'):
            pole_text=' '.join([row_text,str(row.get('group') or '')])
            notations={re.sub(r'\s+','',v).upper() for v in re.findall(r'(?<!\w)([1-4]\s*P\s*\+\s*N)(?!\w)',pole_text,re.I)}
            if str(device['pole_configuration']).upper() not in notations:
                continue
        signal_pattern = r'(?<![\w.])(\d+(?:[.,]\d+)?)\s*(mA|V|Hz)\s*(AC|DC)?\b'
        requirements = [(number.replace(',', '.'),unit.upper(),kind.upper()) for number,unit,kind in re.findall(signal_pattern,source_spec,re.I)]
        published = {(number.replace(',', '.'),unit.upper(),kind.upper()) for number,unit,kind in re.findall(signal_pattern,row_text,re.I)}
        def sig_satisfied(req_num, req_unit, req_kind):
            if any(req_num==n and req_unit==u and (not req_kind or req_kind==k) for n,u,k in published):
                return True
            # Standard 30mA residential/personal protection sensitivity for RCBO/RCCB/ELCB
            if req_unit == 'MA' and float(req_num) == 30.0 and category in {'RCBO', 'RCCB', 'ELCB'}:
                diff_ma = [pn for pn, pu, _ in published if pu == 'MA' and float(pn) != 30.0]
                return not diff_ma
            return False
        if any(not sig_satisfied(number, unit, kind) for number,unit,kind in requirements):
            continue
        if category != 'RCCB' and device.get('icu_ka') and (not _values(row,'icu') or min(_values(row,'icu')) < float(device['icu_ka'])):
            continue
        # A frame name needs its electrical configuration; a complete SKU or rating parameters can identify one row.
        automatic = known_brand and not (row.get('specifications') or {}).get('Phạm vi giá') and (
            exact or (model_match and device.get('poles') and device.get('in_a')) or
            (not sub_codes and device.get('poles') and device.get('in_a'))
        )
        if category == 'CT' and not residual and not ct_ratio_verified:
            automatic = False
        matches.append((row, automatic, exact))
    matches.sort(key=lambda match: (
        not bool(match[0].get('equipment_catalog_id') or match[0].get('has_cad') or match[0].get('cad_price_option_id')),
        not is_db_catalog_brand(match[0].get('brand')),
        match[0].get('source_kind') != 'supplier_pricebook',
        not isinstance(match[0].get('price'), (int, float)) or match[0]['price'] <= 0,
        match[0].get('price') if isinstance(match[0].get('price'), (int, float)) else float('inf'),
        match[0]['id'],
    ))
    matched = bool(matches and matches[0][1] and (len(matches) == 1 or matches[0][2]))
    options = load_price_options() if price_options is None else price_options
    choices = []
    for row, auto, exact in matches[:candidate_limit]:
        choices.append({'price_row_id':public_id(row), 'catalog_id':public_id(row),
                        'sku':row.get('sku') or row['item_name'], 'name':row['item_name'],
                        'brand':row['brand'], 'price':row['price'], 'price_source':'published_pricebook',
                        'specifications':row.get('specifications') or {}, 'auto_selectable':matched or bool(exact) or (bool(matches) and bool(row==matches[0][0])),
                        'equipment_catalog_id':row.get('equipment_catalog_id'),
                        'cad_price_option_id':options.get(row['id']),
                        'vat_status':row.get('vat_status'), 'effective_date':row.get('effective_date'),
                        'reason':f"Mã tương ứng hãng {row['brand']}: {row.get('sku') or row['item_name']}."})
    from app.services.library_review_scope import exact_price_required
    required=exact_price_required({'type':category})
    note='Đã liên kết dòng bảng giá.' if matched else 'Cần chọn mã và cấu hình trong bảng giá.' if matches else 'Chưa có dòng giá phù hợp; cần bổ sung mã hoặc dữ liệu giá.'
    if not required and not matches:
        note='Cầu đấu/phụ kiện không bắt buộc khớp chính xác mã và giá; có thể nhập giá nhà cung cấp khi cần.'
    return {'status':'matched' if matched else 'needs_selection' if matches else 'not_found',
            'exact_price_required':required,
            'price_row_id':public_id(matches[0][0]) if matched else None,
            'row':choices[0] if (matched and choices) else None, 'candidate_count':len(matches), 'candidates':choices,
            'note':note}


def link_devices(devices, rows=None):
    rows = published_rows() if rows is None else rows
    for device in devices:
        data = device if isinstance(device,dict) else device.model_dump()
        panel_match = data.get('pricebook_match') or {}
        if panel_match.get('scope') == 'panel_pricebook':
            # Revalidate the exact selection against today's price. An empty line
            # in the takeoff must also stay empty when the quotation is refreshed.
            choice = data.get('selected_product') or {}
            from app.services.ai.panel_pricebook_selection import CATEGORIES
            kind = str(data.get('category') or '').upper()
            trial = {**data, 'category': CATEGORIES.get(kind, kind), 'detected_brand': '',
                     'selection_source': 'user_selected'}
            verified = None
            if choice.get('price_row_id') and choice.get('sku') == data.get('part_number'):
                matches = match_device(trial, rows)['candidates']
                verified = next((r for r in matches if r['price_row_id'] == choice['price_row_id']
                                 and canonical_brand(r['brand']) == canonical_brand(panel_match.get('brand'))), None)
            code = verified['sku'] if verified else ''
            updates = dict(brand=panel_match.get('brand') or '', sku=code, part_number=code, selected_product=verified,
                           pricebook_match={**panel_match, 'status': 'matched' if verified else 'needs_selection',
                                            'row': verified, 'price_row_id': verified['price_row_id'] if verified else None})
            for key, value in updates.items():
                if isinstance(device, dict):
                    device[key] = value
                else:
                    setattr(device, key, value)
            link_devices(data.get('accompanying_accessories') or [], rows)
            if not isinstance(device, dict):
                device.accompanying_accessories = data.get('accompanying_accessories')
            continue
        match = match_device(data, rows)
        grouped = dict(data.get('catalog_candidates') or {})
        for choice in match['candidates']:
            bucket = grouped.setdefault(choice['brand'], [])
            if not any(c.get('price_row_id')==choice['price_row_id'] for c in bucket):
                bucket.insert(0,choice)
        updates = {'pricebook_match':match, 'catalog_candidates':grouped}

        # Cập nhật mã thiết bị là tên hàng trong bảng giá khi có kết quả khớp
        current_pn = str(data.get('part_number') or '').strip()
        is_generic = not current_pn or '/' in current_pn or is_generic_code(current_pn)
        data_brand = str(data.get('brand') or '').strip()
        is_known = data_brand.casefold() not in {'', 'asian', 'asia', 'oem', '-', '---', 'chưa xác định'}
        candidates = match['candidates']
        if candidates and (is_generic or is_known):
            # Ưu tiên ứng viên cùng hãng với thiết bị chính; nếu không có mới chuyển qua hãng khác
            matching_brand = [c for c in candidates if is_known and canonical_brand(c.get('brand')) == canonical_brand(data_brand)]
            if matching_brand:
                best = matching_brand[0]
            elif is_known and not matching_brand:
                # Nếu hãng yêu cầu không có trong catalog, chuyển sang hãng khác có sẵn
                best = candidates[0]
                updates['brand'] = best['brand']
            else:
                best = candidates[0]
            updates['part_number'] = best['sku']
            updates['sku'] = best['sku']
            if not data.get('selected_product') or data.get('selection_source') != 'user_selected':
                updates['selected_product'] = best
        if isinstance(device,dict):
            device.update(updates)
        else:
            for key,value in updates.items():
                setattr(device,key,value)
        accessories = data.get('accompanying_accessories') or []
        for accessory in accessories:
            if isinstance(accessory,dict):
                link_devices([accessory],rows)
        if accessories and not isinstance(device,dict):
            device.accompanying_accessories = accessories
    return devices
