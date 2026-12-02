"""Carry forward reviewed CHINT CAD links for unchanged configurations."""
from collections import defaultdict
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.catalogtb_browser import _snapshot_path
from app.services.price_row_cad_detail import row_configuration_digest
from app.services.reviewed_product_taxonomy import reviewed_price_row
from scripts.import_dealer_pricebooks import ROOT, read, write

SOCKETS = {
    'CZY08B-01': 'Đế 8 chân dẹp nhỏ', 'CZY14B': 'Đế 14 chân dẹp nhỏ',
    'CZT08B-01': 'Đế 8 chân dẹp lớn', 'CZF08A': 'Đế 8 chân tròn',
}


def model_key(sku):
    return re.sub(r'[-‐‑–—]', '-', sku).upper()


def number(text):
    return re.search(r'\d+(?:[.,]\d+)?', str(text or ''))


def equal_number(left, right):
    a, b = number(left), number(right)
    return a is not None and b is not None and a[0] == b[0]


def same_configuration(old, new):
    sku = old['sku']
    before, after = old['specifications'], new['specifications']
    if sku.startswith('NJR2-'):
        return (new['category'] == 'SOFT_STARTER'
                and equal_number(before.get('Công suất'), after.get('kW'))
                and equal_number(before.get('In (A)'), after.get('Ngõ ra (A)'))
                and '380V' in before.get('Điện áp', '') and '380V' in after.get('Nguồn cấp', ''))
    if sku in SOCKETS:
        return after.get('Phân loại') == SOCKETS[sku] and equal_number(before.get('In (A)'), after.get('Thông số'))
    return (sku == 'NP2-ES542' and after.get('Phân loại') == 'Nút dừng khẩn'
            and before.get('Tiếp điểm') == '1NC' and after.get('NC') == '1')


def add_links(refs, pairs):
    options = refs.get('options', [])
    existing = {option.get('source_row_id') for option in options}
    additions = []
    for option in options:
        pair = pairs.get(option.get('source_row_id'))
        if not pair:
            continue
        old, new = pair
        if (new['id'] in existing or option.get('source_row_configuration_sha256') not in
                {row_configuration_digest(old), row_configuration_digest(reviewed_price_row(old))}):
            continue
        additions.append({**option, 'source_row_id': new['id'], 'source_url': new['source_url'],
                          'source_page': new['source_page'], 'specifications': new['specifications'],
                          'source_row_configuration_sha256': row_configuration_digest(reviewed_price_row(new))})
        existing.add(new['id'])
    if additions:
        refs['options'] = options + additions
    return additions


def main():
    backup = ROOT / 'storage/catalog-pricebooks/before-full-pdf-Chint-2026.pdf.json'
    selected = ROOT / 'app/data/supplier_pricebooks.json'
    current = defaultdict(list)
    for row in read(selected)['items']:
        if row['brand'] == 'CHINT' and row.get('source_url', '').endswith('/Chint-2026.pdf'):
            current[model_key(row['sku'])].append(row)
    pairs = {}
    for old in read(backup):
        matches = current[model_key(old['sku'])]
        if len(matches) == 1 and same_configuration(old, matches[0]):
            pairs[old['id']] = (old, matches[0])
    overlay_path = ROOT / 'app/data/catalogtb_published_information.json'
    overlay = read(overlay_path)
    snapshot = read(_snapshot_path())
    linked = set()
    for profile in overlay['profiles'].values():
        for option in add_links(profile.get('catalog_tham_khao') or {}, pairs):
            linked.add(option['source_row_id'])
    for profile in snapshot['items']:
        add_links(profile.get('catalog_references') or {}, pairs)
    write(overlay_path, overlay)
    write(_snapshot_path(), snapshot)
    print(f'{len(pairs)} matching source configurations; {len(linked)} newly linked price rows.')


if __name__ == '__main__':
    main()
