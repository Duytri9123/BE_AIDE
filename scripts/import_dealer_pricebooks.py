"""Import the dealer's labelled model/price tables into the equipment pricebook."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.import_himel_pricebook import read, write

DEALER = 'https://dailythietbidiencongnghiep.com/wp-content/uploads/'
BOOKS = {
    'DELAB-2026.pdf': ('DELAB', '2026/09/', '03/2026', '2026-03-01', 8, 5, 2),
    'Selec-07-2026.pdf': ('Selec', '2026/10/', '07/2026', None, None, 13, 1),
    'MIKRO-01-2026.pdf': ('Mikro', '2026/09/', '01/2026', None, None, 1, 1),
}
PRICE = re.compile(r'[1-9]\d{0,2}(?:[.,]\d{3})+')
CABLE_PRICE = re.compile(r'[1-9]\d{0,2}(?:[.,]\d{3})*')
CODE = re.compile(r'[A-Z0-9][A-Z0-9 ./+()~–_-]{1,90}', re.I)
VAT_PROOF = {
    'DELAB': 'Giá chưa bao gồm thuế GTGT 8%',
    'Selec': 'Bảng giá trên chưa bao gồm thuế VAT',
    'Mikro': 'Chưa bao gồm VAT',
}
CABLE_BOOKS = {
    'Cadivi-4-2026.pdf': ('CADIVI', '2026/09/', '04/2026', '2026-04-06', {8: 19, 10: 114}),
    'DAPHACO-2026.pdf': ('DAPHACO', '2026/09/', '03/2026', '2026-03-10', {8: 4}),
    'LION-06.2026.pdf': ('LION', '2026/10/', '06/2026', '2026-06-04', {8: 4, 10: 32}),
}
INCLUSIVE_BOOKS = {'Autonic-2025.pdf': 'Autonics', 'Hitachi-2025.pdf': 'Hitachi'}
INCLUSIVE_COUNTS = {'Autonics': 362, 'Hitachi': 84}
AUTONICS_PRINTED_CODE = re.compile(r'[a-z0-9][a-z0-9 ,./+()~–_*-]{1,75}', re.I)
HIMEL_DEALER = DEALER + '2026/09/Himel-2026.pdf'
HIMEL_SOURCE = '0f985488d65d4a901e1046c545c23da94ad85535de8024553eb9727ad9f799c1'


def compact(value):
    return ' '.join((value or '').split())


def model_cell(brand, value):
    if brand == 'Mikro':
        # Keep multiple printed models together when the source supplies one price.
        value = re.sub(r'^RƠLE .*? (?=[A-Z]+\d)', '', value)
        value = re.sub(r'\s+\([^)]*\)$', '', value)
        value = re.sub(r'\s*-\s*', '-', value)
    elif brand == 'Selec':
        value = re.sub(r'\s+\(\d+\s*x\s*\d+\)$', '', value, flags=re.I)
    return value


def category(text):
    text = text.casefold()
    rules = (
        ('POWER_FACTOR_CONTROLLER', ('power factor reg', 'power factor contr', 'điều khiển bù', 'điều khiển tụ bù')),
        ('EARTH_LEAKAGE_RELAY', ('earth leakage', 'dòng rò')),
        ('RELAY', ('earth fault', 'overcurrent', 'chạm đất', 'quá dòng', 'bảo vệ')),
        ('PHASE_RELAY', ('voltage monitoring', 'mất pha')),
        ('CT', ('current transformer', 'biến dòng dạng', 'biến dòng hở')),
        ('TIMER', ('timer', 'định thời')),
        ('METER', ('meter', 'đồng hồ đo')),
        ('CONTROLLER', ('điều khiển', 'controller')),
    )
    return next((code for code, terms in rules if any(term in text for term in terms)), 'ACCESSORY')


def photo(page, cell, images, folder, stem, apply):
    if not cell:
        return None
    cell = pymupdf.Rect(cell)
    matches = []
    for image in images:
        box = pymupdf.Rect(image['bbox'])
        if box.is_empty or min(box.width, box.height) < 18:
            continue
        if (box & cell).get_area() / box.get_area() >= .96:
            matches.append(box)
    if len(matches) != 1:
        return None
    box = matches[0]
    if apply:
        folder.mkdir(parents=True, exist_ok=True)
        page.get_pixmap(matrix=pymupdf.Matrix(220 / max(box.width, box.height), 220 / max(box.width, box.height)),
                        clip=box, alpha=False).save(folder / (stem + '.png'))
    return '/catalog-images/' + folder.name + '/' + stem + '.png'


def parse(path, apply):
    brand, subdir, edition, date, rate, vat_page, sku_col = BOOKS[path.name]
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    url = DEALER + subdir + path.name
    checked = datetime.now(timezone.utc).isoformat()
    folder = ROOT / 'storage/catalog-images' / (brand.lower() + '-dealer')
    items, pending = [], []
    with pymupdf.open(path) as doc:
        if VAT_PROOF[brand].casefold() not in compact(doc[vat_page - 1].get_text()).casefold():
            raise ValueError(f'VAT declaration changed in {path.name}')
        for page in doc:
            images = page.get_image_info()
            group = brand
            for table_index, table in enumerate(page.find_tables().tables):
                if table.col_count < sku_col + 2:
                    continue
                for index, row in enumerate(table.extract()):
                    cells = [compact(value) for value in row]
                    nonempty = [value for value in cells if value]
                    if len(nonempty) == 1 and len(nonempty[0]) > 8:
                        group = nonempty[0]
                    sku_label = cells[sku_col]
                    sku = model_cell(brand, sku_label)
                    amount = cells[-1]
                    if not PRICE.fullmatch(amount):
                        continue
                    if not CODE.fullmatch(sku) or not re.search(r'[A-Z]', sku, re.I) or not re.search(r'\d', sku):
                        pending.append({'page': page.number + 1, 'cells': cells})
                        continue
                    description = ' · '.join(cells[sku_col + 1:-1]).strip(' ·')
                    price = int(re.sub(r'\D', '', amount))
                    stamp = hashlib.sha256(f'{sha}:{page.number}:{table_index}:{index}'.encode()).hexdigest()[:18]
                    image = photo(page, table.rows[index].cells[sku_col-1], images, folder, stamp, apply)
                    headings = ['Mã hàng', 'Mô tả', 'Đơn giá chưa VAT (VNĐ)']
                    specs = {'Mô tả': description} if description else {}
                    item = {'id': f'dealer-pdf:{stamp}', 'sku': sku, 'item_name': sku_label, 'name': sku_label,
                            'brand': brand, 'group': group, 'category': category(group + ' ' + sku_label + ' ' + description),
                            'price': price, 'currency': 'VND', 'source_kind': 'supplier_pricebook',
                            'source_label': f'Bảng giá {brand} {edition}', 'source_url': url,
                            'source_sha256': sha, 'source_page': page.number + 1, 'checked_at': checked,
                            'edition': edition, 'effective_date': date, 'vat_status': 'excluded',
                            'vat_status_evidence': {'page': vat_page, 'statement': VAT_PROOF[brand]},
                            'specifications': specs, 'columns': headings, 'cells': [sku_label, description, f'{price:,}']}
                    if rate is not None:
                        item.update(vat_rate_percent=rate, vat_rate_evidence=item['vat_status_evidence'])
                    if image:
                        item['image_url'] = image
                    items.append(item)
    if not items:
        raise ValueError(f'No labelled prices found in {path.name}')
    return brand, items, pending


def parse_cables(path):
    brand, subdir, edition, date, tax_pages = CABLE_BOOKS[path.name]
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    url = DEALER + subdir + path.name
    checked = datetime.now(timezone.utc).isoformat()
    items, pending = [], []
    with pymupdf.open(path) as doc:
        for rate, page_number in tax_pages.items():
            text = compact(doc[page_number - 1].get_text()).casefold()
            if f'thuế giá trị gia tăng {rate}%' not in text:
                raise ValueError(f'VAT declaration changed in {path.name}')
        for page in doc:
            words = page.get_text('words')
            for table_index, table in enumerate(page.find_tables().tables):
                cells = [[compact(value) for value in row] for row in table.extract()]
                table_rows = table.rows
                tax_header = next((i for i, row in enumerate(cells[:6])
                                   if 'CHƯA THUẾ GTGT' in row and 'CÓ THUẾ GTGT' in row), None)
                model_header_index = next((i for i, row in enumerate(cells[:6]) if 'MÃ SẢN PHẨM' in row), None)
                if tax_header is None or model_header_index is None:
                    continue
                model_header = cells[model_header_index]
                sku_col = model_header.index('MÃ SẢN PHẨM')
                unit_col = model_header.index('ĐƠN VỊ TÍNH')
                net_col = cells[tax_header].index('CHƯA THUẾ GTGT')
                gross_col = cells[tax_header].index('CÓ THUẾ GTGT')
                group = brand
                for index, row in enumerate(cells[tax_header + 1:], tax_header + 1):
                    if brand != 'CADIVI' and not row[0].isdigit():
                        if row[0] and not any(row[1:]):
                            group = row[0]
                        continue
                    if brand == 'CADIVI' and not re.match(r'^\d{8}', row[sku_col]):
                        if any(row) and not any(re.search(r'\d{8}', value) for value in row):
                            group = ' '.join(value for value in row if value)
                        elif any(row):
                            pending.append({'page': page.number + 1, 'cells': row})
                        continue
                    _, y0, _, y1 = table_rows[index].bbox
                    row_words = [word for word in words if y0 <= (word[1] + word[3]) / 2 < y1]

                    def field(header, column):
                        x0, _, x1, _ = table_rows[header].cells[column]
                        selected = [word for word in row_words if x0 <= (word[0] + word[2]) / 2 < x1]
                        selected.sort(key=lambda word: word[5:])
                        return unicodedata.normalize('NFC', ' '.join(word[4] for word in selected))

                    sku = field(model_header_index, sku_col)
                    net_text, gross_text = (field(tax_header, column) for column in (net_col, gross_col))
                    if not (net_text or gross_text):
                        continue
                    if (not sku or (brand == 'CADIVI' and not re.fullmatch(r'\d{8}', sku))
                            or not CABLE_PRICE.fullmatch(net_text) or not CABLE_PRICE.fullmatch(gross_text)):
                        pending.append({'page': page.number + 1, 'cells': row})
                        continue
                    net, gross = (int(re.sub(r'\D', '', value)) for value in (net_text, gross_text))
                    rates = [rate for rate in tax_pages if (net * (100 + rate) + 50) // 100 == gross]
                    if brand == 'CADIVI' and rates == [10] and page.number + 1 not in {113, 114}:
                        rates = []
                    if len(rates) != 1:
                        pending.append({'page': page.number + 1, 'cells': row})
                        continue
                    rate = rates[0]
                    unit = field(model_header_index, unit_col)
                    specs = {'Đơn vị tính': unit, 'Giá gồm VAT theo PDF (VNĐ)': f'{gross:,}'}
                    for label in ('TÊN SẢN PHẨM', 'ĐIỆN ÁP', 'TIÊU CHUẨN'):
                        if label in model_header:
                            value = field(model_header_index, model_header.index(label))
                            if value:
                                specs[label.capitalize()] = value
                    stamp = hashlib.sha256(f'{sha}:{page.number}:{table_index}:{index}'.encode()).hexdigest()[:18]
                    evidence = {'page': tax_pages[rate], 'statement': f'Thuế giá trị gia tăng {rate}%',
                                'price_page': page.number + 1, 'net_vnd': net, 'gross_vnd': gross}
                    items.append({
                        'id': f'dealer-pdf:{stamp}', 'sku': sku, 'item_name': sku, 'name': sku, 'brand': brand,
                        'group': group, 'category': 'CABLE', 'price': net, 'currency': 'VND',
                        'source_kind': 'supplier_pricebook', 'source_label': f'Bảng giá {brand} {edition}',
                        'source_url': url, 'source_sha256': sha, 'source_page': page.number + 1,
                        'checked_at': checked, 'edition': edition, 'effective_date': date, 'vat_status': 'excluded',
                        'vat_status_evidence': evidence, 'vat_rate_percent': rate, 'vat_rate_evidence': evidence,
                        'specifications': specs, 'columns': ['Mã hàng', 'Đơn vị tính', 'Đơn giá chưa VAT (VNĐ)'],
                        'cells': [sku, unit, f'{net:,}'],
                    })
    if not items:
        raise ValueError(f'No labelled cable prices found in {path.name}')
    return brand, items, pending


def parse_inclusive(path, apply):
    brand = INCLUSIVE_BOOKS[path.name]
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    url = DEALER + '2026/09/' + path.name
    checked = datetime.now(timezone.utc).isoformat()
    image_dir = ROOT / 'storage/catalog-images' / (brand.lower() + '-dealer')
    items, pending = [], []
    with pymupdf.open(path) as doc:
        for page in doc:
            position = len(items)
            images = page.get_image_info()
            for table_index, table in enumerate(page.find_tables().tables):
                data = table.extract()
                for header_index, row in enumerate(data):
                    keys = [compact(value).casefold() for value in row]
                    if 'hình ảnh' in keys and any(key.startswith('mã hàng') for key in keys):
                        break
                else:
                    continue
                if not any('đơn giá' in key and '(đã vat)' in key for key in keys):
                    continue
                code_col = next(i for i, key in enumerate(keys) if key.startswith('mã hàng'))
                amount_col = next(i for i, key in enumerate(keys) if 'đơn giá' in key and '(đã vat)' in key)
                photo_col = keys.index('hình ảnh')
                table_rows = table.rows
                group = brand
                previous_image_cell = None
                for index, raw in enumerate(data):
                    cells = [compact(value) for value in raw]
                    if index != header_index and cells[0] and not any(cells[1:]):
                        group = cells[0]
                        previous_image_cell = None
                    if index <= header_index or not PRICE.fullmatch(cells[amount_col]):
                        continue
                    sku = (raw[code_col] or '').strip().split('\n', 1)[0].strip()
                    valid_sku = (AUTONICS_PRINTED_CODE.fullmatch(sku) and ('-' in sku or re.search(r'\d', sku))
                                 if brand == 'Autonics' else CODE.fullmatch(sku) and re.search(r'\d', sku))
                    if not valid_sku:
                        pending.append({'page': page.number + 1, 'cells': cells})
                        continue
                    price = int(re.sub(r'\D', '', cells[amount_col]))
                    spec = {compact(row[i]): value for i, value in enumerate(cells)
                            if value and keys[i] and keys[i] != 'stt' and i not in (code_col, photo_col, amount_col)}
                    description = ' · '.join(spec.values())
                    stamp = hashlib.sha256(f'{sha}:{page.number}:{table_index}:{index}'.encode()).hexdigest()[:18]
                    image_cell = table_rows[index].cells[photo_col]
                    if image_cell:
                        previous_image_cell = image_cell
                    image = photo(page, previous_image_cell, images, image_dir, stamp, apply)
                    item = {
                        'id': f'dealer-pdf:{stamp}', 'sku': sku, 'item_name': sku, 'name': sku, 'brand': brand,
                        'group': group, 'category': 'INVERTER' if brand == 'Hitachi' else category(group + ' ' + description),
                        'price': price, 'currency': 'VND', 'source_kind': 'supplier_pricebook',
                        'source_label': f'Bảng giá {brand} 2025', 'source_url': url, 'source_sha256': sha,
                        'source_page': page.number + 1, 'checked_at': checked, 'edition': '2025',
                        'effective_date': None, 'vat_status': 'included', 'price_basis': 'gross_list',
                        'vat_status_evidence': {'page': page.number + 1, 'statement': row[amount_col]},
                        'specifications': spec, 'columns': ['Mã hàng', 'Thông số', 'Đơn giá đã VAT (VNĐ)'],
                        'cells': [sku, description, f'{price:,}'],
                    }
                    if image:
                        item['image_url'] = image
                    items.append(item)
            amounts = Counter(int(re.sub(r'\D', '', word[4])) for word in page.get_text('words')
                              if PRICE.fullmatch(word[4]))
            matched = Counter(item['price'] for item in items[position:])
            if amounts != matched:
                pending.append({'page': page.number + 1, 'missing_amounts': dict(amounts - matched),
                                'unmatched_amounts': dict(matched - amounts)})
    if apply and (pending or len(items) != INCLUSIVE_COUNTS[brand]):
        raise ValueError(f'Unresolved priced rows in {path.name}: {pending}')
    return brand, items, pending


def enrich_himel(rows, folder, apply):
    """Use VAT 10% only for matching, unambiguous model and price pairs."""
    dealer = folder / 'Himel-2026.pdf'
    sha = hashlib.sha256(dealer.read_bytes()).hexdigest()
    options = {}
    with pymupdf.open(dealer) as doc:
        if 'đã bao gồm VAT 10%' not in compact(doc[0].get_text()):
            raise ValueError('Himel dealer VAT declaration changed')
        for page in doc:
            lines = [compact(line) for line in page.get_text().splitlines() if compact(line)]
            for code, amount in zip(lines, lines[1:]):
                if re.fullmatch(r'H[A-Z0-9-]{3,35}', code, re.I) and PRICE.fullmatch(amount):
                    price = int(re.sub(r'\D', '', amount))
                    options.setdefault(code.upper(), {}).setdefault(price, page.number + 1)
    original = ROOT / 'storage/catalog-pricebooks/himel-2026-06.pdf'
    if hashlib.sha256(original.read_bytes()).hexdigest() != HIMEL_SOURCE:
        raise ValueError('Himel scan changed, recheck the product photo coordinates')
    pictures = {}
    for page, prefix, boxes in (
        (6, 'HDB3WN', [(92,248,146,349),(80,368,155,470),(70,503,173,599),(72,628,174,725)]),
        (7, 'HDB9H63A', [(103,221,153,332),(95,362,160,461),(86,496,177,601),(80,632,176,737)]),
    ):
        for poles, box in enumerate(boxes, 1):
            pictures[f'{prefix}{poles}'] = (page, box)
    pictures.update({
        'HDCAP3V': (19, (65,211,163,354)),
        'HBSM0045': (19, (49,375,175,636)),
        'HBSM0025': (19, (66,638,157,754)),
        'HDY3N406': (10, (78,158,176,268)),
    })
    with pymupdf.open(original) as doc:
        for prefix, (page, coords) in pictures.items():
            image = ROOT / 'storage/catalog-images/himel' / f'{prefix.lower()}.png'
            if apply:
                image.parent.mkdir(parents=True, exist_ok=True)
                sheet = doc[page - 1]
                sx, sy = sheet.rect.width / 595, sheet.rect.height / 842
                x0, y0, x1, y1 = coords
                sheet.get_pixmap(matrix=pymupdf.Matrix(2, 2),
                                 clip=pymupdf.Rect(x0*sx, y0*sy, x1*sx, y1*sy)).save(image)
    count = images = 0
    for row in rows:
        if row.get('source_sha256') != HIMEL_SOURCE:
            continue
        sku = row['sku'].upper()
        prices = options.get(sku, {})
        if len(prices) == 1 and row['price'] in prices and not row.get('identity_status'):
            row.update(vat_rate_percent=10, vat_rate_evidence={
                'source_url': HIMEL_DEALER, 'source_sha256': sha, 'vat_page': 1,
                'matching_price_page': prices[row['price']], 'match': 'same_model_and_vnd_list_price',
            })
            count += 1
        prefix = next((key for key in pictures if sku.startswith(key)), None)
        if prefix:
            row['image_url'] = f'/catalog-images/himel/{prefix.lower()}.png'
            images += 1
    return {'matched_vat_10_rows': count, 'with_photos': images}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--inclusive-only', action='store_true')
    args = parser.parse_args()
    batches = [parse_inclusive(args.folder / name, args.apply) for name in INCLUSIVE_BOOKS]
    if not args.inclusive_only:
        batches.extend(parse(args.folder / name, args.apply) for name in BOOKS)
        batches.extend(parse_cables(args.folder / name) for name in CABLE_BOOKS)
    data = ROOT / 'app/data'
    price_path = data / 'supplier_pricebooks.json'
    policy_path = data / 'pricebook_authorities.json'
    doc_path = data / 'catalog_documents.json'
    payload, policies, docs = map(read, (price_path, policy_path, doc_path))
    brands = {brand for brand, _, _ in batches}
    previous = [row for row in payload['items'] if row['brand'] in brands]
    payload['items'] = [row for row in payload['items'] if row['brand'] not in brands]
    audit_path = data / 'dealer_pricebook_import_review.json'
    audit = read(audit_path) if audit_path.is_file() else {}
    if not args.inclusive_only:
        audit['Himel'] = enrich_himel(payload['items'], args.folder, args.apply)
    dika_rows = 0
    for row in payload['items']:
        if row['brand'] == 'Shihlin' and row.get('vat_rate_percent') == 10 and row.get('vat_rate_evidence'):
            row['price_basis'] = 'gross_list'
            row['columns'] = ['Đơn giá đã VAT (VNĐ)' if re.match(r'^\s*(?:Đơn giá|Giá bán)', str(col), re.I) else col
                              for col in row['columns']]
        if row.get('source_sha256') == 'd40237b3c908363ec273e91849b59f3b069ea644f3c79214cf6091773fd07def':
            # The reviewed 11-page DIKA edition prints prices without declaring VAT.
            row.update(vat_status='unknown', price_basis='source_list')
            row['columns'] = ['Đơn giá theo PDF (VNĐ)' if re.match(r'^\s*(?:Đơn giá|Giá bán)', str(col), re.I) else col
                              for col in row['columns']]
            dika_rows += 1
    if dika_rows:
        audit['CHINT DIKA'] = {'rows': dika_rows, 'vat': 'unknown', 'reviewed_pdf_pages': 11}
    for brand, rows, pending in batches:
        first = rows[0]
        payload['items'].extend(rows)
        models = {}
        for row in rows:
            models.setdefault(row['sku'], []).append(row['id'])
        payload['manufacturers'][brand] = {'models': models, 'edition': first['edition']}
        policies['manufacturers'][brand] = {
            'exclusive': True, 'source_sha256': first['source_sha256'], 'source_url': first['source_url'],
            'effective_date': first['effective_date'], 'row_ids': [row['id'] for row in rows],
            'reason': 'User-selected dealer PDF with verified model and price columns.',
        }
        docs['items'] = [doc for doc in docs['items'] if doc.get('url') != first['source_url']]
        docs['items'].append({'brand': brand, 'title': first['source_label'], 'url': first['source_url'],
                              'effective_date': first['effective_date'], 'checked_at': first['checked_at'],
                              'download_urls': [first['source_url']], 'status': 'source_document'})
        audit[brand] = {'rows': len(rows), 'with_photos': sum(bool(r.get('image_url')) for r in rows),
                        'source': first['source_url'], 'vat': first['vat_status'],
                        'vat_rates': dict(Counter(str(row.get('vat_rate_percent')) for row in rows)),
                        'source_sha256': first['source_sha256'],
                        'ambiguous_price_cells': pending}
    if args.apply:
        previous_path = args.folder / 'replaced-price-rows.json'
        if not previous_path.exists():
            write(previous_path, previous)
        for path, data_value in ((price_path, payload), (policy_path, policies), (doc_path, docs)):
            write(path, data_value)
        write(audit_path, audit)
    print(json.dumps({key: {**value, **({'ambiguous_price_cells': len(value['ambiguous_price_cells'])}
                                       if 'ambiguous_price_cells' in value else {})}
                      for key, value in audit.items()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
