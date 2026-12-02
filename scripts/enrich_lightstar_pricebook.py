"""Attach documented LightStar VAT and product images from the selected 2022 PDF."""
from collections import defaultdict
import hashlib
from pathlib import Path
import re
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.import_dealer_pricebooks import ROOT, compact, photo, read, write

SOURCE_SHA = '4b0da63e660cf45b1266cf804bcfab5a3b8fdeace550e736aa2015b40d9099af'
VAT_STATEMENT = 'This price list is NOT included 10% VAT'


def main(path):
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha != SOURCE_SHA:
        raise ValueError('The selected LightStar source changed')
    price_path = ROOT / 'app/data/supplier_pricebooks.json'
    payload = read(price_path)
    rows = [row for row in payload['items'] if row.get('source_sha256') == sha]
    pages = {row['source_page'] for row in rows}
    image_dir = ROOT / 'storage/catalog-images/lightstar'
    matches = defaultdict(list)
    with pymupdf.open(path) as doc:
        if VAT_STATEMENT not in compact(doc[12].get_text()):
            raise ValueError('VAT declaration absent in the transformer section')
        for page_number in pages:
            page = doc[page_number - 1]
            images = page.get_image_info()
            for table in page.find_tables().tables:
                if table.col_count != 5:
                    continue
                current_picture = None
                for index, cells in enumerate(table.extract()):
                    _, sku, _, _, amount = map(compact, cells)
                    if not sku or not re.fullmatch(r'\d{1,3}(?:,\d{3})+', amount):
                        continue
                    price = int(amount.replace(',', ''))
                    picture_cell = table.rows[index].cells[0]
                    if picture_cell:
                        current_picture = picture_cell
                    matches[(page_number, sku, price)].append((page, images, current_picture))
        for row in rows:
            key = (row['source_page'], row['sku'], row['price'])
            candidates = matches[key]
            if len(candidates) != 1:
                raise ValueError(f'Price row lacks a unique model and exact amount in the source: {key}')
        for row in rows:
            key = (row['source_page'], row['sku'], row['price'])
            page, images, cell = matches[key][0]
            filename = re.sub(r'[^a-z0-9-]', '-', row['sku'].lower())
            image = photo(page, cell, images, image_dir, filename, True)
            row.update(vat_status='excluded', vat_rate_percent=10, vat_rate_evidence={
                'source_sha256': sha, 'source_url': row['source_url'], 'page': 13, 'statement': VAT_STATEMENT,
            })
            if image:
                row['image_url'] = image
    write(price_path, payload)
    print(f'LightStar: {len(rows)} rows verified at 10% VAT; '
          f'{sum(bool(row.get("image_url")) for row in rows)} rows with PDF images.')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
