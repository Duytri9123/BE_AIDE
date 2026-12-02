"""Keep each physical priced row in the recovered Mennekes 2023 pricebook."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.replace_pdf_pricebooks import Book, MONEY, ROOT, compact, photo, publish, quantity, source_item, write

BOOK = Book('Mennekes', 'Mennekes-2023.pdf',
            'https://dona-electric.com/wp-content/uploads/2023/08/B%E1%BA%A3ng-Gi%C3%A1-%E1%BB%94-C%E1%BA%AFm-C%C3%B4ng-Nghi%E1%BB%87p-Menekes-1-2023.pdf',
            '2023', 8, 'excluded', vat_page=2)
EXPECTED_PAGES = {2: 39, 3: 33, 4: 33, 5: 21, 6: 15}


def main(folder, apply):
    path = folder / BOOK.filename
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    checked = datetime.now(timezone.utc).isoformat()
    items, coverage = [], []
    photos = ROOT.parent / 'AIDE/packages/cad-viewer-example/public/catalog-images/pdf-mennekes'
    with pymupdf.open(path) as doc:
        assert len(doc) == 8 and not doc.is_repaired and '2023' in doc[0].get_text()
        for page_number, page in enumerate(doc, 1):
            before = len(items)
            images = page.get_image_info() if apply else []
            for table_index, table in enumerate(page.find_tables().tables):
                values, grid = table.extract(), table.rows
                assert table.col_count in (7, 8) and 'before VAT' in compact(values[0][-1])
                description, image_cell = '', None
                for row_number, raw in enumerate(values[2:], 2):
                    values_clean = list(map(compact, raw))
                    if values_clean[1]:
                        description = values_clean[1]
                    image_cell = grid[row_number].cells[0] or image_cell
                    if not MONEY.fullmatch(values_clean[-1]):
                        continue
                    labels = ('230 V', '400 V') if table.col_count == 8 else ('380–440 V',)
                    variants = {label: code for label, code in zip(labels, values_clean[5:-1], strict=True) if code}
                    assert variants, (page_number, row_number, raw)
                    model = ' / '.join(variants.values())
                    props = {'Cấp bảo vệ': values_clean[2], 'Dòng định mức (A)': values_clean[3],
                             'Số cực': values_clean[4], **variants}
                    if description:
                        props['Mô tả theo PDF'] = description
                    row = source_item(BOOK, sha, checked, page_number, f'{table_index}:{row_number}',
                                      model, model, 'Phích cắm và ổ cắm công nghiệp', props, values_clean[-1])
                    row['category'] = 'WIRING_ACCESSORY'
                    if apply and image_cell:
                        bounds = grid[row_number].bbox
                        if image_cell[1] <= (bounds[1] + bounds[3]) / 2 <= image_cell[3]:
                            url = photo(page, image_cell, images, photos, row['id'].split(':')[1], True)
                            if url:
                                row['image_url'] = url
                    items.append(row)
            source = Counter(quantity(w[4]) for w in page.get_text('words') if MONEY.fullmatch(w[4]))
            extracted = Counter(r['price'] for r in items[before:])
            assert extracted == source and extracted.total() == EXPECTED_PAGES.get(page_number, 0)
            coverage.append({'page': page_number, 'pdf_priced_cells': source.total(), 'extracted_prices': extracted.total()})
    report = {'brand': BOOK.brand, 'source': BOOK.url, 'sha256': sha, 'rows': len(items), 'unresolved': [],
              'pages': coverage, 'with_photos': sum(bool(row.get('image_url')) for row in items)}
    if apply:
        publish([(BOOK, items, report, path)], ROOT / 'storage/catalog-pricebooks')
    write(folder / 'mennekes-full-audit.json', report)
    print(f'Mennekes {len(items)} priced cells, {report["with_photos"]} with photos.')


if __name__ == '__main__':
    main(Path(sys.argv[1]), '--apply' in sys.argv[2:])
