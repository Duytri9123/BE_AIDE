"""Import all priced rows in the multi-brand Mun Hean June 2026 PDF."""
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.replace_pdf_pricebooks import Book, MONEY, ROOT, compact, photo, publish, quantity, source_item, write

BOOK = Book('Mun Hean', 'MUN-HEAN-2026.pdf', 'https://dona-electric.com/wp-content/uploads/2026/06/MUN-HEAN-2026.pdf',
            '06/2026', 10, 'excluded', 8, '2026-06-01', vat_page=1)
EXPECTED_BRANDS = {'Mun Hean': 129, 'KSTAR': 9, 'Hakel': 3, 'Janitza': 2, 'SKYDER': 3, 'SFERE': 6}


def source_brand(page, index):
    # The source prints merged logo cells in the maker column. Page 6
    # continues the MH relay family documented by the manufacturer's catalog.
    if page == 1:
        return 'KSTAR'
    if page == 3:
        if index in range(10, 13):
            return 'Hakel'
        if index in (14, 15):
            return 'Janitza'
        if index in (16, 17, 18):
            return 'SKYDER'
    if page == 4 and index in (3, 4, 5, 8, 9, 10):
        return 'SFERE'
    return BOOK.brand


def main(folder, apply):
    source = folder / BOOK.filename
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    items = defaultdict(list)
    coverage = []
    with pymupdf.open(source) as doc:
        assert len(doc) == BOOK.pages and not doc.is_repaired
        assert '1/6/2026' in doc[0].get_text() and 'chưa VAT 8 %' in compact(doc[0].get_text())
        for number, page in enumerate(doc, 1):
            page_amounts = Counter()
            images = page.get_image_info() if apply else []
            for table_index, table in enumerate(page.find_tables().tables):
                assert table.col_count == 6
                grid = table.rows
                description_group, image_rect = '', None
                for index, raw in enumerate(table.extract()):
                    _, _, product, model, description, amount = map(compact, raw)
                    if product and product != 'Sản phẩm':
                        description_group = product
                    image_rect = grid[index].cells[1] or image_rect
                    if number == 7 and model.startswith('CTZ '):
                        price_line = next(line for line in (raw[4] or '').splitlines() if MONEY.fullmatch(line.strip()))
                        amount = price_line.strip()
                        description = compact((raw[4] or '').replace(price_line, ''))
                    if not MONEY.fullmatch(amount):
                        continue
                    brand = source_brand(number, index)
                    if number == 3 and index in (3, 4, 5):
                        suffix = {3: '2000', 4: '2500', 5: '3200'}[index]
                        model = f'S3-{suffix}-4P-D (Ie {suffix}A)'
                        assert model in compact(page.get_text())
                    assert model
                    tax_override = 'VAT 10%' in model
                    book = replace(BOOK, brand=brand, rate=10, vat_page=number) if tax_override else replace(BOOK, brand=brand)
                    specs = {'Mô tả theo PDF': description} if description else {}
                    if description_group:
                        specs['Nhóm theo PDF'] = description_group
                    row = source_item(book, sha, now, number, f'{table_index}:{index}', model, model,
                                      description_group or brand, specs, amount)
                    if number == 1:
                        row['category'] = 'UPS'
                    elif number == 2 or (number == 3 and index in (3, 4, 5)):
                        row['category'] = 'ATS'
                    elif brand == 'Hakel':
                        row['category'] = 'SPD'
                    elif brand in ('Janitza', 'SKYDER', 'SFERE'):
                        row['category'] = 'METER'
                    elif number in (7, 8, 9) and not tax_override:
                        row['category'] = 'CT'
                    if apply and image_rect:
                        bounds = grid[index].bbox
                        midpoint = (bounds[1] + bounds[3]) / 2
                        if image_rect[1] <= midpoint <= image_rect[3]:
                            dest = ROOT.parent / 'AIDE/packages/cad-viewer-example/public/catalog-images/pdf-munhean'
                            url = photo(page, image_rect, images, dest, row['id'].split(':')[1], True)
                            if url:
                                row['image_url'] = url
                    items[brand].append(row)
                    page_amounts[row['price']] += 1
            printed = Counter(quantity(w[4]) for w in page.get_text('words') if MONEY.fullmatch(w[4]))
            assert printed == page_amounts, (number, printed - page_amounts, page_amounts - printed)
            coverage.append({'page': number, 'pdf_priced_cells': printed.total(), 'extracted_prices': page_amounts.total()})

    totals = {brand: len(rows) for brand, rows in items.items()}
    assert totals == EXPECTED_BRANDS, totals
    reports = {brand: {'brand': brand, 'source': BOOK.url, 'sha256': sha, 'rows': count, 'unresolved': [],
                       'with_photos': sum(bool(row.get('image_url')) for row in items[brand])}
               for brand, count in totals.items()}
    if apply:
        publish([(replace(BOOK, brand=brand), rows, reports[brand], source) for brand, rows in items.items()],
                ROOT / 'storage/catalog-pricebooks')
    write(folder / 'munhean-multi-brand-audit.json', {'brands': reports, 'pages': coverage, 'total': sum(totals.values())})
    print(totals)


if __name__ == '__main__':
    main(Path(sys.argv[1]), '--apply' in sys.argv[2:])
