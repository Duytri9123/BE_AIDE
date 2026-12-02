"""Reconcile existing Schneider model rows to the dealer industrial PDF."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.services.catalogtb_browser import _snapshot_path
from app.services.price_row_cad_detail import row_configuration_digest
from scripts.import_himel_pricebook import read, write

BRAND = 'Schneider Electric'
URL = 'https://dailythietbidiencongnghiep.com/wp-content/uploads/2026/10/Schneider-CN-2026.pdf'
AMOUNT = re.compile(r'[1-9]\d{0,2}(?:[.,]\d{3})+')
MODEL = re.compile(r'[A-Z][A-Z0-9_/-]{4,}')
VAT = re.compile(r'inclusive of VAT|đã bao gồm VAT|incl\.\s*VAT', re.I)


def center(word):
    return (word[1] + word[3]) / 2


def observations(source, models):
    result = defaultdict(set)
    with pymupdf.open(source) as document:
        if len(document) != 282 or not any('05.2026' in p.get_text() for p in list(document)[:6]):
            raise ValueError('Expected the May 2026 industrial pricebook')
        for page in document:
            text = page.get_text()
            if not VAT.search(text):
                continue
            lanes = defaultdict(list)
            words = page.get_text('words')
            for w in words:
                lanes[round(center(w))].append(w)
            for code in words:
                key = code[4].upper()
                if key not in models:
                    continue
                right = sorted((word for y in range(round(center(code))-4, round(center(code))+5)
                                for word in lanes[y] if word[0] >= code[2] and abs(center(word)-center(code)) < 3),
                               key=lambda word: word[0])
                for word in right:
                    token = word[4]
                    if word[0]-code[2] > 145 or (MODEL.fullmatch(token) and re.search(r'\d', token)):
                        break
                    if AMOUNT.fullmatch(token):
                        result[key].add((int(re.sub(r'\D', '', token)), page.number+1))
    return result


def reconcile(source, apply):
    data = ROOT / 'app/data'
    price_path = data / 'supplier_pricebooks.json'
    payload = read(price_path)
    rows = [row for row in payload['items'] if row['brand'] == BRAND]
    checksum = hashlib.sha256(source.read_bytes()).hexdigest()
    checked = datetime.now(timezone.utc).isoformat()
    found = observations(source, {row['sku'].strip().upper() for row in rows})
    decisions, pending, changes = {}, [], []
    for row in rows:
        key = row['sku'].strip().upper()
        locs = found.get(key, set())
        prices = {price for price, _ in locs}
        if len(prices) != 1:
            pending.append({'id': row['id'], 'sku': row['sku'], 'observed_prices': sorted(prices)})
            continue
        price = next(iter(prices))
        page = min(p for v, p in locs if v == price)
        old_digest = row_configuration_digest(row)
        if row.get('price') != price:
            changes.append({'id': row['id'], 'sku': row['sku'], 'before': row.get('price'), 'after': price, 'page': page})
        row.update(price=price, source_url=URL, source_sha256=checksum, source_page=page, checked_at=checked,
                   edition='05/2026', effective_date=None, vat_status='included', price_basis='gross_list',
                   vat_status_evidence={'page': page, 'statement': 'Giá trên đã bao gồm VAT'})
        row.pop('vat_rate_percent', None)
        row.pop('vat_rate_evidence', None)
        from app.services.net_catalog_prices import PRICE_COLUMN
        for i, col in enumerate(row.get('columns') or []):
            if PRICE_COLUMN.match(str(col).strip()):
                row['columns'][i] = 'Đơn giá đã VAT (VNĐ)'
                if i < len(row['cells']):
                    row['cells'][i] = f'{price:,}'
        decisions[row['id']] = (old_digest, row)
    stated = {'rows_examined': len(rows), 'matched_rows': len(decisions), 'changed_prices': len(changes),
              'pending_rows': len(pending), 'pdf_sha256': checksum, 'vat_status': 'included',
              'vat_rate_percent': None, 'source': URL}
    print(json.dumps(stated, ensure_ascii=False))
    if not apply:
        return
    if len(decisions) < 4000:
        raise ValueError('Insufficient coverage for this source selection')
    archive = ROOT / 'storage/catalog-pricebooks'
    archive.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, archive / 'schneider-industrial-2026-05.pdf')
    backup = archive / 'schneider-before-dealer-2026-05.json'
    if not backup.exists():
        original = read(price_path)
        write(backup, [row for row in original['items'] if row['brand'] == BRAND])
    policy_path = data / 'pricebook_authorities.json'
    authorities = read(policy_path)
    authorities['manufacturers'][BRAND] = {
        'exclusive': True, 'source_url': URL, 'source_sha256': checksum, 'row_ids': list(decisions),
        'effective_date': None, 'reason': 'User-selected industrial PDF, price observed adjacent to the exact model.',
    }

    def update_refs(refs):
        for option in (refs or {}).get('options', []):
            decision = decisions.get(option.get('source_row_id'))
            if not decision:
                continue
            previous, row = decision
            if option.get('source_row_configuration_sha256') == previous:
                option['source_row_configuration_sha256'] = row_configuration_digest(row)
            option.update(source_url=URL, source_page=row['source_page'])

    overlay_path = data / 'catalogtb_published_information.json'
    overlay = read(overlay_path)
    for profile in overlay['profiles'].values():
        update_refs(profile.get('catalog_tham_khao'))
    snapshot = read(_snapshot_path())
    for profile in snapshot['items']:
        update_refs(profile.get('catalog_references'))

    write(source.parent / 'schneider-reconciliation.json', {**stated, 'updated_prices': changes, 'unresolved': pending})
    write(price_path, payload)
    write(overlay_path, overlay)
    write(_snapshot_path(), snapshot)
    write(policy_path, authorities)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    reconcile(args.source, args.apply)
