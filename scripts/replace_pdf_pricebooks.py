"""Replace a manufacturer's complete priced equipment rows from a selected PDF."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import shutil
import sys
import unicodedata

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.ai.manufacturer_registry import canonical_brand
from scripts.import_dealer_pricebooks import DEALER, ROOT, category, compact, photo, read, write

MONEY = re.compile(r'[1-9]\d{0,2}(?:(?:,\d{3})+|(?:\.\d{3})+)')
CODE_HEADER = re.compile(r'^(?:mã (?:hàng|đặt hàng|sản phẩm)|model(?: no\.?)?|item code)')
PRICE_HEADER = re.compile(r'^(?:đơn giá|giá(?: \(| bán)|price ?list|unit price)')
PICTURE_HEADER = re.compile(r'^(?:hình ảnh|image|picture|photo)')


@dataclass(frozen=True)
class Book:
    brand: str
    filename: str
    url: str
    edition: str
    pages: int
    status: str = 'unknown'
    rate: int | None = None
    effective: str | None = None
    valid_until: str | None = None
    vat_page: int | None = None


BOOKS = {
    'lightstar': Book('LightStar', 'lightstar-2022-reviewed.pdf',
                      'https://www.thegioidien.com/PrPricelist/Lightstar-Pricelist-2022.pdf',
                      '2022', 25, 'excluded', 10, vat_page=13),
    'drosseln': Book('Drosseln Matrix', 'Drosseln-Matrix-2024.pdf',
                      DEALER + '2026/09/Drosseln-Matrix-2024.pdf', '2024', 3, 'excluded', vat_page=3),
    'gic': Book('GIC', 'GIC-2025.pdf', DEALER + '2026/09/GIC-2025.pdf', '2025–2026', 12,
                'included', 10, '2025-04-15', '2026-04-15', 1),
    'mitsubishi': Book('Mitsubishi Electric', 'Bang-Gia-Mitsubishi-T6-2026.pdf',
                       DEALER + '2026/10/Bang-Gia-Mitsubishi-T6-2026.pdf', '06/2026', 20),
    'chint': Book('CHINT', 'Chint-2026.pdf', DEALER + '2026/09/Chint-2026.pdf', '2026', 30),
    'idec': Book('IDEC', 'Idec-2024.pdf', DEALER + '2026/09/Idec-2024.pdf', '2024', 9),
    'fuji': Book('Fuji Electric', 'Fuji-2024.pdf', DEALER + '2026/09/Fuji-2024.pdf', '2024', 21),
    'delixi': Book('Delixi', 'DELIXI-2026.pdf', DEALER + '2026/10/DELIXI-2026.pdf', '2026', 16, 'included', vat_page=4),
    'hanyoung': Book('Hanyoung Nux', 'HANYOUNG-2024.pdf', DEALER + '2026/09/HANYOUNG-2024.pdf', '2024', 32),
    'samwha': Book('Samwha', 'EOCR-2026.pdf', DEALER + '2026/10/EOCR-2026.pdf', '2026', 2),
    'hana': Book('Hana Korea', 'EOCR-2026.pdf', DEALER + '2026/10/EOCR-2026.pdf', '2026', 2),
    'tangent': Book('Tangent Korea', 'EOCR-2026.pdf', DEALER + '2026/10/EOCR-2026.pdf', '2026', 2),
    'hyundai': Book('HD Hyundai Electric', 'Hyundai-2025.pdf', DEALER + '2026/09/Hyundai-2025.pdf',
                    '06/2024', 10, effective='2024-06-01'),
}
REVIEWED_COUNTS = {'lightstar': 410, 'drosseln': 34, 'gic': 177, 'mitsubishi': 409, 'chint': 607,
                   'idec': 183, 'delixi': 257, 'hanyoung': 1603, 'fuji': 571, 'samwha': 3, 'hana': 6,
                   'tangent': 2, 'hyundai': 457}
EOCR_LABELS = {'Samwha': 'Samwha DSP', 'Hana Korea': 'Hana Korea', 'Tangent Korea': 'Tangent Korea'}
DELIXI_MODEL = re.compile(r'(?:CD|FC|FD|JKL|BK|XJ|JSZ|LD|LAY|AN)[A-Z\d/-]+', re.I)
FUJI_CODE_X = {13: (345, 455), 14: (325, 400), 15: (325, 400),
               17: (132, 205), 18: (145, 225), 19: (130, 196), 20: (145, 250)}
FUJI_CODE = re.compile(r'(?:BM|BZ|SC|SK|SZ|FRN|TP-)[A-Z0-9./-]+')
HYUNDAI_WRAPPED_PRICES = {
    'HGP400S-H': ('7 ,875,000', '7,875,000'),
    'HGE400E 3P': ('10,690,00', '10,690,000'),
    'HGE400S 3P': ('0\n11,340,00', '11,340,000'),
    'HGE630S 3P': ('0\n17,620,000', '17,620,000'),
}


def normalized(value):
    return unicodedata.normalize('NFKC', compact(value)).casefold()


def quantity(value):
    return int(re.sub(r'[^0-9]', '', value))


def layout_header(row):
    keys = [normalized(value) for value in row]
    codes = [i for i, key in enumerate(keys) if CODE_HEADER.match(key)]
    prices = [i for i, key in enumerate(keys) if PRICE_HEADER.match(key)]
    picture = next((i for i, key in enumerate(keys) if PICTURE_HEADER.match(key)), None)
    if len(codes) == len(prices) == 1:
        return codes[0], prices[0], picture, row


def row_box(table_row):
    return pymupdf.Rect(table_row.bbox)


def merged_cell(last, col, rect, y):
    original = rect or last.get(col)
    if original and original[1] - 0.2 <= y <= original[3] + 0.2:
        return original


def page_context(book, page):
    if book.brand == 'LightStar':
        groups = ((4, 'Đồng hồ kim'), (13, 'Biến dòng và biến áp đo lường'), (14, 'Điện trở shunt'),
                  (19, 'Đồng hồ số'), (20, 'Rơle dòng rò và biến dòng thứ tự không'),
                  (22, 'Bộ chuyển đổi tín hiệu'), (23, 'Thiết bị hiệu chuẩn'), (24, 'Bộ sạc ắc quy'),
                  (25, 'Thiết bị khác'))
        return next(group for end, group in groups if page.number + 1 <= end)
    if book.brand == 'HD Hyundai Electric':
        return ('Hàng tồn mã cũ' if page.number >= 8 else
                ('ACB' if page.number in (5, 6) else book.brand))
    return book.brand


def hyundai_layout(page, width, rows, lane):
    if page in (6, 7) and width == 5:
        labels = [None, None, 'Icu (kA)', None, None]
        return (0, 1, None, labels) if lane == 0 else (3, 4, None, labels)
    found = next((header for row in rows[:6] if (header := layout_header(row))), None)
    if found:
        return found
    labels = [None] * width
    if page in (1, 2) and width in (4, 5):
        labels[1:3] = ['Dòng định mức', 'Icu (kA)']
    elif page == 4 and width == 7:
        labels[1:3], labels[5] = ['Số cực', 'Dòng định mức'], 'Icu (kA)'
    elif page == 5 and width in (3, 4, 5):
        labels[1] = 'Thông số'
        if width >= 4:
            labels[2] = 'Dùng cho hoặc công suất'
        if width == 5:
            labels[3] = 'Điện áp cuộn hút'
    elif page == 9 and width in (3, 4):
        labels[1] = 'Dòng định mức'
        if width == 4:
            labels[2] = 'Icu (kA)'
    elif page == 10 and width == 6:
        labels[1] = 'Thông số'
    else:
        return None
    return 0, width - 1, None, labels


def hyundai_stock_appendix(book, sha, checked, page, words):
    # These two pages have ruled lists to the right or below the main grids.
    items = []
    for i, w in enumerate(words):
        if not MONEY.fullmatch(w[4]):
            continue
        x, y = w[0], (w[1] + w[3]) / 2
        if page == 9 and x > 510 and 282 < y < 454:
            left, cutoff, group = 293, 330, 'Khởi động từ tồn kho'
        elif page == 9 and 233 < x < 245 and 679 < y < 707:
            left, cutoff, group = 25, None, 'Phụ kiện tồn kho'
        elif page == 10 and 210 < x < 220 and 373 < y < 399:
            left, cutoff, group = 20, 128, 'ACB tồn kho'
        elif page == 10 and 440 < x < 449 and 339 < y < 367:
            left, cutoff, group = 295, None, 'Phụ kiện tồn kho'
        else:
            continue
        lane = sorted((a for a in words if left < a[0] and a[2] < x and abs((a[1] + a[3]) / 2 - y) < 2.1),
                      key=lambda a: a[0])
        name = ' '.join(a[4] for a in lane if cutoff is None or a[0] < cutoff)
        if not name:
            raise ValueError(f'Missing Hyundai description at page {page}, y={y}')
        details = ' '.join(a[4] for a in lane if cutoff is not None and a[0] >= cutoff)
        items.append(source_item(book, sha, checked, page, f'appendix:{i}', name if cutoff else '', name, group,
                                 {'Thông số theo PDF': details} if details else {}, w[4]))
    return items


def item_category(group, description):
    text = normalized(group)
    for code, terms in (
        ('ACCESSORY', ('phụ kiện', 'tiếp điểm phụ', 'cuộn ngắt', 'tay xoay', 'cuộn bảo vệ thấp áp')),
        ('SOFT_STARTER', ('khởi động mềm',)),
        ('CONTACTOR', ('khởi động từ', 'contactor')),
        ('OVERLOAD_RELAY', ('rơ le nhiệt', 'relay nhiệt')),
        ('PUSHBUTTON', ('nút nhấn', 'nút dừng khẩn')),
        ('TRANSFORMER', ('biến áp',)),
        ('LIMIT_SWITCH', ('công tắc hành trình',)),
        ('FUSE_HOLDER', ('đế cầu chì',)),
        ('FUSE', ('dây chảy', 'cầu chì')),
    ):
        if any(term in text for term in terms):
            return code
    for code in ('MCCB', 'MCB', 'ACB', 'RCBO', 'RCCB', 'ELCB', 'ATS'):
        if re.search(rf'\b{code}\b', text, re.I):
            return code
    return category(f'{group} {description}')


def source_item(book, sha, checked, page, position, sku, name, group, specs, amount):
    stamp = hashlib.sha256(f'{sha}:{page}:{position}'.encode()).hexdigest()[:22]
    item = {
        'id': f'pdf-priced:{stamp}', 'sku': sku, 'item_name': name, 'name': name,
        'brand': book.brand, 'group': group, 'category': item_category(group, ' · '.join(specs.values())),
        'price': quantity(amount), 'currency': 'VND', 'source_kind': 'supplier_pricebook',
        'source_label': f'Bảng giá {book.brand} {book.edition}', 'source_url': book.url,
        'source_sha256': sha, 'source_page': page, 'checked_at': checked, 'edition': book.edition,
        'effective_date': book.effective, 'valid_until': book.valid_until, 'vat_status': book.status,
        'price_basis': 'source_list', 'specifications': specs,
        'columns': ['Mã hàng', *specs, 'Đơn giá (VNĐ)'], 'cells': [name, *specs.values(), amount],
    }
    if book.vat_page is not None:
        proof = {'source_url': book.url, 'source_sha256': sha, 'page': book.vat_page}
        item['vat_status_evidence'] = proof
        if book.rate is not None:
            item.update(vat_rate_percent=book.rate, vat_rate_evidence=proof)
    return item


def delixi_rows(book, sha, checked, page, words):
    items, pending = [], []
    vats = 'giá trên đã bao gồm vat'
    if page.number + 1 in range(4, 15) and vats not in normalized(page.get_text()):
        raise ValueError(f'VAT statement missing on Delixi page {page.number + 1}')
    for i, word in enumerate(words):
        if not MONEY.fullmatch(word[4]):
            continue
        y = (word[1] + word[3]) / 2
        lane = sorted((w for w in words if w[2] < word[0] and abs((w[1] + w[3]) / 2 - y) < 2.5),
                      key=lambda w: w[0])
        codes = [w for w in lane if DELIXI_MODEL.fullmatch(w[4].rstrip(',')) and re.search(r'\d', w[4])]
        if len(codes) != 1:
            pending.append({'page': page.number + 1, 'amount': word[4], 'cells': [w[4] for w in lane]})
            continue
        code = codes[0]
        sku = code[4].rstrip(',')
        details = ' '.join(w[4] for w in lane if w[0] > code[0])
        group = next((label for prefix, label in (
            ('CDB6LES', 'RCBO'), ('CDB6', 'MCB'), ('CDM', 'MCCB'), ('CDL', 'RCCB'),
            ('CDC', 'Contactor'), ('CDR', 'Rơ le nhiệt'), ('JKL', 'Điều khiển tụ bù'),
            ('CDYN', 'Chống sét'), ('JSZ', 'Timer'), ('LD', 'Đèn báo'),
        ) if sku.upper().startswith(prefix)), book.brand)
        items.append(source_item(book, sha, checked, page.number + 1, i, sku, sku, group,
                                 {'Thông số theo PDF': details} if details else {}, word[4]))
    return items, pending


def fuji_rows(book, sha, checked, page_number, words):
    lower, upper = FUJI_CODE_X[page_number]
    group = 'Biến tần và phụ kiện' if page_number >= 17 else ('Khởi động từ và phụ kiện' if page_number >= 14 else 'Bảo vệ động cơ')
    items, pending = [], []
    for i, word in enumerate(words):
        if not MONEY.fullmatch(word[4]):
            continue
        y = (word[1] + word[3]) / 2
        lane = sorted((w for w in words if w[2] < word[0] and abs((w[1] + w[3]) / 2 - y) < 2.4),
                      key=lambda w: w[0])
        codes = [w for w in lane if lower <= w[0] <= upper and FUJI_CODE.fullmatch(w[4])]
        if len(codes) != 1:
            pending.append({'page': page_number, 'amount': word[4], 'cells': [w[4] for w in lane]})
            continue
        sku = codes[0][4]
        left = 0 if page_number == 13 else (160 if page_number in {14, 15} else lower)
        details = ' '.join(w[4] for w in lane if w is not codes[0] and w[0] >= left)
        item = source_item(book, sha, checked, page_number, i, sku, sku, group,
                           {'Thông số theo PDF': details} if details else {}, word[4])
        if sku.startswith('FRN'):
            item['category'] = 'INVERTER'
        items.append(item)
    return items, pending


def eocr_brand_rows(book, sha, checked, page):
    items = []
    for table_index, table in enumerate(page.find_tables().tables):
        for row_index, row in enumerate(table.extract()):
            if len(row) < 4 or compact(row[3]) != EOCR_LABELS[book.brand] or not MONEY.fullmatch(compact(row[2])):
                continue
            sku = compact(row[1])
            if not sku or not compact(row[0]).isdigit():
                raise ValueError(f'Unreadable EOCR row {row_index} on page {page.number + 1}')
            specs = {'Thương hiệu ghi trên PDF': EOCR_LABELS[book.brand]}
            if details := ' · '.join(compact(value) for value in row[4:] if compact(value)):
                specs['Thông số theo PDF'] = details
            items.append(source_item(book, sha, checked, page.number + 1, f'{table_index}:{row_index}',
                                     sku, sku, 'Rơ le bảo vệ', specs, compact(row[2])))
    return items


def parse_rows(book, source, apply):
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    checked = datetime.now(timezone.utc).isoformat()
    image_dir = ROOT / 'storage/catalog-images' / f'pdf-{book.brand.lower().replace(" ", "-")}'
    items, unresolved, coverage = [], [], []
    with pymupdf.open(source) as doc:
        if doc.is_repaired or len(doc) != book.pages:
            raise ValueError(f'Unexpected PDF integrity or page count in {source.name}')
        if book.rate is not None:
            statement = compact(doc[book.vat_page - 1].get_text())
            if not re.search(rf'VAT\s*{book.rate}%|{book.rate}%\s*VAT', statement, re.I):
                raise ValueError(f'Expected VAT statement is absent in {source.name}')
        if book.brand == 'Drosseln Matrix' and 'giá chưa bao gồm thuế gtgt' not in normalized(doc[2].get_text()):
            raise ValueError(f'Expected VAT statement is absent in {source.name}')
        if book.brand == 'HD Hyundai Electric' and 'Áp dụng 01/06/2024' not in doc[0].get_text():
            raise ValueError(f'Effective date statement is absent in {source.name}')
        previous_layouts = {}
        for page in doc:
            page_number = page.number + 1
            words = page.get_text('words')
            images = page.get_image_info() if apply else []
            page_book = book
            if book.brand == 'Mitsubishi Electric':
                effective = re.search(r'Áp dụng\s+(\d{2})/(\d{2})/(\d{4})', page.get_text())
                if effective is None:
                    raise ValueError(f'No effective date on Mitsubishi page {page_number}')
                day, month, year = effective.groups()
                page_book = replace(book, effective=f'{year}-{month}-{day}')
            detected = {}
            group = page_context(book, page)
            page_start = len(items)
            use_fuji_lanes = book.brand == 'Fuji Electric' and page_number in FUJI_CODE_X
            tables = page.find_tables().tables if (book.brand not in EOCR_LABELS
                                                   and book.brand != 'Delixi' and not use_fuji_lanes) else ()
            if book.brand == 'Delixi' and page_number in range(4, 15):
                found, pending = delixi_rows(book, sha, checked, page, words)
                items.extend(found)
                unresolved.extend(pending)
            elif use_fuji_lanes:
                found, pending = fuji_rows(book, sha, checked, page_number, words)
                items.extend(found)
                unresolved.extend(pending)
            elif book.brand in EOCR_LABELS:
                items.extend(eocr_brand_rows(book, sha, checked, page))
            table_passes = [(table, lane) for table in tables
                            for lane in ((0, 1) if book.brand == 'HD Hyundai Electric' and page_number in (6, 7) else (None,))]
            for table_index, (table, lane) in enumerate(table_passes):
                # Heading tables and data grids can be separate on the same page.
                layouts = previous_layouts if book.brand in {'Fuji Electric', 'IDEC'} else detected
                grid = table.rows
                values = table.extract()
                observed = next((header for row in values[:6] if (header := layout_header(row))), None)
                if observed:
                    detected[table.col_count] = observed
                    previous_layouts[table.col_count] = observed
                layout = observed or layouts.get(table.col_count)
                if layout is None and book.brand == 'Mitsubishi Electric' and page_number == 16 and table.col_count == 4:
                    layout = (1, 3, 0, ['Hình ảnh', 'Mã hàng', 'Dùng cho', 'Đơn giá'])
                if book.brand == 'IDEC' and page_number == 9 and table.col_count == 4:
                    layout = (0, 3, None, ['Mã hàng', 'Diễn giải', 'Đóng gói', 'Đơn giá'])
                if book.brand == 'HD Hyundai Electric':
                    layout = hyundai_layout(page_number, table.col_count, values, lane)
                if not layout:
                    continue
                code, price, picture, labels = layout
                merged = {}
                seen_values = {}
                for index, (row, table_row) in enumerate(zip(values, grid, strict=True)):
                    if layout_header(row):
                        merged.clear()
                        seen_values.clear()
                        continue
                    if (row[0] and not any(row[1:]) and not MONEY.fullmatch(compact(row[0]))
                            and not compact(row[0]).startswith(('*', '•'))):
                        title = compact(row[0])
                        if not normalized(title).startswith('loại '):
                            group = title
                    rect = row_box(table_row)
                    midpoint = (rect.y0 + rect.y1) / 2
                    for col, cell in enumerate(table_row.cells):
                        if cell:
                            merged[col] = cell
                            seen_values[col] = row[col]
                    amounts = [part.strip() for part in (row[price] or '').splitlines() if part.strip()]
                    if book.brand == 'HD Hyundai Electric' and page_number == 2:
                        correction = HYUNDAI_WRAPPED_PRICES.get(compact(row[code]))
                        if correction and (row[price] or '').strip() == correction[0]:
                            amounts = [correction[1]]
                    if not amounts or not any(MONEY.search(part) for part in amounts):
                        continue
                    if any(not MONEY.fullmatch(part) and part not in {'-', '–', '—'} for part in amounts):
                        unresolved.append({'page': page_number, 'table': table_index, 'row': index,
                                           'reason': 'ambiguous price cell', 'cells': row})
                        continue
                    model = compact(row[code])
                    if not model and merged_cell(merged, code, table_row.cells[code], midpoint):
                        model = compact(seen_values.get(code))
                    models = [compact(x) for x in (row[code] or '').splitlines() if compact(x)]
                    if len(amounts) > 1 and len(models) != len(amounts):
                        unresolved.append({'page': page_number, 'table': table_index, 'row': index,
                                           'reason': 'combined model and price spans', 'cells': row})
                        continue
                    specs = {}
                    for col, header in enumerate(labels):
                        if col in (price, picture, code) or not compact(header) or normalized(header) == 'stt':
                            continue
                        inherited = seen_values.get(col) if merged_cell(merged, col, table_row.cells[col], midpoint) else None
                        if cell_text := compact(row[col] or inherited):
                            label = {'số cực': 'Số cực', 'dòng cắt': 'Dòng cắt',
                                     'dòng định mức': 'Dòng định mức'}.get(normalized(header), compact(header))
                            specs[label] = cell_text
                    for split_index, amount in enumerate(amounts):
                        if amount in {'-', '–', '—'}:
                            continue
                        sku = models[split_index] if len(amounts) > 1 else model
                        description = ' · '.join(specs.values())
                        if not sku and not description:
                            unresolved.append({'page': page_number, 'table': table_index, 'row': index,
                                               'reason': 'no readable model or description', 'cells': row})
                            continue
                        name = sku or next(iter(specs.values()))
                        item = source_item(page_book, sha, checked, page_number, f'{table_index}:{index}:{split_index}',
                                           sku, name, group, specs, amount)
                        if apply and picture is not None:
                            image_cell = merged_cell(merged, picture, table_row.cells[picture], midpoint)
                            if image := photo(page, image_cell, images, image_dir, item['id'].split(':')[1], True):
                                item['image_url'] = image
                        items.append(item)
            if book.brand == 'HD Hyundai Electric' and page_number in (9, 10):
                items.extend(hyundai_stock_appendix(page_book, sha, checked, page_number, words))
            # Count source amounts independently of the grid extractor. PDF notes
            # and identifiers with the same punctuation are reviewed separately.
            price_only_from = 500 if book.brand == 'Fuji Electric' and page_number in {3, 7} else 0
            source_amounts = Counter(quantity(word[4]) for word in words
                                     if MONEY.fullmatch(word[4]) and word[0] >= price_only_from)
            if book.brand in EOCR_LABELS:
                source_amounts = Counter()
                tag = EOCR_LABELS[book.brand]
                for match in re.finditer(r'(?P<price>\d{1,3}(?:,\d{3})+)\s+' + re.escape(tag), compact(page.get_text())):
                    source_amounts[quantity(match['price'])] += 1
            if book.brand == 'Delixi' and page_number == 2:
                # Company introduction states a workforce of over 15,000.
                source_amounts.subtract({15000: 1})
            if book.brand == 'HD Hyundai Electric' and page_number == 2:
                for i, token in enumerate(words[:-1]):
                    following = words[i + 1]
                    if token[4] in {'10,690,00', '11,340,00'} and following[4] == '0' and token[5] == following[5]:
                        source_amounts[quantity(token[4] + '0')] += 1
                    if token[4] == '7' and following[4] == ',875,000' and token[5:7] == following[5:7]:
                        source_amounts[7875000] += 1
            extracted_amounts = Counter(row['price'] for row in items[page_start:])
            coverage.append({'page': page_number, 'pdf_currency_tokens': source_amounts.total(),
                             'extracted_prices': extracted_amounts.total(),
                             'missing_amounts': dict(source_amounts - extracted_amounts),
                             'unexpected_amounts': dict(extracted_amounts - source_amounts)})
    report = {'brand': book.brand, 'source': book.url, 'sha256': sha, 'rows': len(items),
              'with_photos': sum(bool(r.get('image_url')) for r in items),
              'unresolved': unresolved, 'pages': coverage}
    return items, report


def preserve_identical_rows(incoming, previous):
    key = lambda row: tuple(row.get(k) for k in ('source_sha256', 'source_page', 'sku', 'price'))
    old_by_key = defaultdict(list)
    for row in previous:
        old_by_key[key(row)].append(row)
    counts = Counter(map(key, incoming))
    for row in incoming:
        identity = key(row)
        if counts[identity] == 1 and len(old_by_key[identity]) == 1:
            old = old_by_key[identity][0]
            if not old['id'].startswith('pdf-priced:'):
                # Existing CAD links hash the source configuration and row ID.
                row['id'] = old['id']
                row['specifications'] = old['specifications']
                row['category'] = old['category']
            if old.get('image_url'):
                row['image_url'] = old['image_url']


def publish(batches, archive):
    data = ROOT / 'app/data'
    paths = [data / name for name in ('supplier_pricebooks.json', 'pricebook_authorities.json', 'catalog_documents.json')]
    prices, authorities, documents = map(read, paths)
    counts_by_file = Counter(book.filename for book, _, _, _ in batches)
    for book, rows, report, source in batches:
        brand = canonical_brand(book.brand)
        previous = [r for r in prices['items'] if canonical_brand(r.get('brand')) == brand]
        preserve_identical_rows(rows, previous)
        shared_file = brand in EOCR_LABELS or counts_by_file[book.filename] > 1
        backup_name = f'{brand}-{book.filename}' if shared_file else book.filename
        backup = archive / f'before-full-pdf-{backup_name}.json'
        if not backup.exists():
            write(backup, previous)
        shutil.copy2(source, archive / ('selected-full-' + book.filename))
        prices['items'] = [r for r in prices['items'] if canonical_brand(r.get('brand')) != brand] + rows
        models = defaultdict(list)
        for row in rows:
            models[row['sku']].append(row['id'])
        prices['manufacturers'][brand] = {'models': dict(models), 'edition': book.edition}
        authorities['manufacturers'][brand] = {
            'exclusive': True, 'source_sha256': report['sha256'], 'source_url': book.url,
            'effective_date': book.effective, 'valid_until': book.valid_until,
            'expected_priced_rows': len(rows), 'row_ids': [row['id'] for row in rows],
            'reason': 'Complete selected PDF equipment price rows.',
        }
        documents['items'] = [d for d in documents['items'] if canonical_brand(d.get('brand')) != brand]
        documents['items'].append({
            'brand': brand, 'title': f'Bảng giá {brand} {book.edition}', 'url': book.url,
            'effective_date': book.effective, 'valid_until': book.valid_until,
            'checked_at': rows[0]['checked_at'], 'download_urls': [book.url], 'status': 'source_document',
        })
        original_count = len(read(backup))
        report.update(replaced_rows=original_count, with_photos=sum(bool(r.get('image_url')) for r in rows))
    for path, payload in zip(paths, (prices, authorities, documents), strict=True):
        pending = path.with_suffix('.pending')
        write(pending, payload)
        pending.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('books', choices=sorted(BOOKS), nargs='+')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    batches = []
    for key in args.books:
        book = BOOKS[key]
        source = args.folder / book.filename
        rows, report = parse_rows(book, source, args.apply)
        write(args.folder / f'{key}-full-audit.json', report)
        print(key, len(rows), len(report['unresolved']),
              [(p['page'], p['pdf_currency_tokens'], p['extracted_prices'])
               for p in report['pages'] if p['pdf_currency_tokens'] != p['extracted_prices']], flush=True)
        if args.apply:
            if (len(rows) != REVIEWED_COUNTS.get(key) or report['unresolved']
                    or any(page['missing_amounts'] or page['unexpected_amounts'] for page in report['pages'])):
                raise ValueError(f'Unresolved priced rows remain in {book.filename}')
            batches.append((book, rows, report, source))
    if args.apply:
        publish(batches, ROOT / 'storage/catalog-pricebooks')
        for key, (_, _, report, _) in zip(args.books, batches, strict=True):
            write(args.folder / f'{key}-full-audit.json', report)


if __name__ == '__main__':
    main()
