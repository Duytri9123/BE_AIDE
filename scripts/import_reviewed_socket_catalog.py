"""Publish the reviewed price cells of the January 2025 scanned catalog."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.replace_pdf_pricebooks import Book, DEALER, ROOT, publish, read, source_item, write

SOURCE_NAME = 'MEIKOSHA-DENKI-2025.pdf'
URL = DEALER + '2026/09/' + SOURCE_NAME
REVIEW = Path(__file__).with_name('meikosha_2025_reviewed_rows.json')
BRAND_COUNTS = {'Meikosha': 91, 'American Denki': 138, 'Kagasel': 1, 'ASE': 3}
PAGE_COUNTS = {2: 20, 3: 24, 4: 20, 5: 19, 6: 8, 7: 6, 8: 19, 9: 20,
               10: 20, 11: 21, 12: 24, 13: 28, 14: 1, 15: 3}


def pdf_box(page, normalized):
    x0, y0, x1, y1 = normalized
    assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
    return pymupdf.Rect(x0 * page.rect.width, y0 * page.rect.height,
                        x1 * page.rect.width, y1 * page.rect.height)


def main(folder, apply):
    path = folder / SOURCE_NAME
    manifest = read(REVIEW)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    assert sha == manifest['source_sha256']
    validated = manifest['items']
    assert Counter(r['page'] for r in validated) == PAGE_COUNTS
    assert Counter(r['brand'] for r in validated) == BRAND_COUNTS
    assert len({(r['page'], tuple(r['price_box'])) for r in validated}) == len(validated)
    checked = datetime.now(timezone.utc).isoformat()
    grouped, books = defaultdict(list), {}
    pictures = ROOT.parent / 'AIDE/packages/cad-viewer-example/public/catalog-images/pdf-meikosha-denki'
    with pymupdf.open(path) as doc:
        assert len(doc) == manifest['pages'] == 16 and not doc.is_repaired
        for index, reviewed in enumerate(validated):
            number, brand = reviewed['page'], reviewed['brand']
            page = doc[number - 1]
            pdf_box(page, reviewed['price_box'])
            assert reviewed['sku'] and type(reviewed['price']) is int and reviewed['price'] > 0
            vat = 10 if brand == 'ASE' else None
            books[brand] = Book(brand, SOURCE_NAME, URL, '01/2025', 16, 'included', vat, vat_page=number)
            group, category = {
                'Meikosha': ('Phích cắm và ổ cắm', 'WIRING_ACCESSORY'),
                'American Denki': ('Phích cắm và ổ cắm công nghiệp', 'WIRING_ACCESSORY'),
                'Kagasel': ('Cảm biến quang điện', 'SENSOR'),
                'ASE': ('Đèn pha LED năng lượng mặt trời', 'LIGHTING'),
            }[brand]
            row = source_item(books[brand], sha, checked, number, f'scan:{index}', reviewed['sku'],
                              reviewed['sku'], group, {}, f'{reviewed["price"]:,}')
            row.update(category=category, source_price_box=reviewed['price_box'])
            if apply and 'photo_box' in reviewed:
                pictures.mkdir(parents=True, exist_ok=True)
                name = row['id'].split(':')[-1] + '.png'
                doc[number - 1].get_pixmap(matrix=pymupdf.Matrix(1.8, 1.8), alpha=False,
                                           clip=pdf_box(page, reviewed['photo_box'])).save(pictures / name)
                row['image_url'] = f'/catalog-images/pdf-meikosha-denki/{name}'
            grouped[brand].append(row)
    reports = {b: {'brand': b, 'source': URL, 'sha256': sha, 'rows': len(items),
                   'with_photos': sum(bool(r.get('image_url')) for r in items)}
               for b, items in grouped.items()}
    if apply:
        publish([(books[b], items, reports[b], path) for b, items in grouped.items()],
                ROOT / 'storage/catalog-pricebooks')
    write(folder / 'meikosha-denki-full-audit.json', {'brands': reports, 'pages': PAGE_COUNTS,
                                                      'total': len(validated)})
    print(f'{len(validated)} rows, {BRAND_COUNTS}')


if __name__ == '__main__':
    main(Path(sys.argv[1]), '--apply' in sys.argv[2:])
