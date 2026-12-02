"""Recover separately printed price rows omitted by the original ABB ordering-code import."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.pricebook_authority import publish_authority
from scripts.refresh_abb_selected_pricebook import ROOT, SOURCE_HASH, read, write

ORDER_PRICE = re.compile(
    r'(?<!\w)((?:[12][A-Z]{2,4}|GJF|SK|M125)[A-Z0-9-]{5,19})\s+'
    r'(?:\d{1,2}\s+)?([1-9]\d{0,2}(?:,\d{3})+)(?:\.00)?(?!\d|[.,]\d)'
)
AMOUNT = re.compile(r'\d{1,3}(?:,\d{3})+')
EXPECTED_BY_PAGE = {
    45: 4, 46: 7, 47: 21, 48: 6, 67: 2, 80: 5, 86: 3, 90: 8,
    109: 2, 116: 8, 120: 15, 147: 1, 151: 2, 168: 6, 190: 2,
}
GROUPS = {
    45: 'Phụ kiện Tmax XT', 46: 'Phụ kiện Tmax XT', 47: 'Phụ kiện Tmax XT', 48: 'Phụ kiện Tmax XT',
    67: 'Phần cố định ACB Emax2', 80: 'Phụ kiện liên động Emax2', 86: 'Phụ kiện cầu dao OT',
    90: 'Phụ kiện cầu dao OT', 109: 'Contactor EK', 116: 'Phụ kiện công tắc tơ AX',
    120: 'Khởi động mềm PSE · Tải nặng', 147: 'MCB · S80', 151: 'Phụ kiện thiết bị mô-đun',
    168: 'Phụ kiện tủ điện Mistral', 190: 'Công tắc chống nước IP66',
}


def equipment_metadata(page, code, prefix, slot):
    model = ' '.join(prefix.split())
    specs = {'Mã đặt hàng': code}
    kind = 'ACCESSORY'
    if page == 67:
        model = 'E4.2 W FP Iu=4000 hoặc V · Phần cố định'
        specs['Số cực'] = ('3P', '4P')[slot]
    elif page == 80 and code in {'1SDA073889R1', '1SDA073890R1', '1SDA073891R1'}:
        model = f'Tấm gắn liên động {model.removeprefix("Cáp liên động ")}'
        specs['Số cực'] = '3P'
    elif page == 109:
        model = re.search(r'\bEK[\d-]+\b', model)[0]
        kind = 'CONTACTOR'
    elif page == 120:
        model = re.findall(r'\bPSE[\d-]+\b', model)[-1]
        specs['Ứng dụng theo PDF'] = 'Heavy-duty start, class 30, in-line'
        ratings = re.findall(r'\d+(?:\.\d+)?', prefix.rsplit(model, 1)[0])[-4:]
        specs.update(zip(('Công suất 230 V (kW)', 'Công suất 400 V (kW)', 'Công suất 500 V (kW)',
                          'Dòng định mức (A)'), ratings, strict=True))
        kind = 'SOFT_STARTER'
    elif page == 147:
        model, kind = 'S804N-C32', 'MCB'
        specs.update({'Số cực': '4P', 'In (A)': '32'})
    elif page == 168:
        model = ('Tấm che mặt tủ Mistral 41W · 12 đường' if code == '1SPE007715F5650'
                 else f'Cầu đấu dây Mistral · {model}')
    elif page == 190:
        model = re.search(r'\bWSW\d+\b', model)[0]
        kind = 'WIRING_ACCESSORY'
    return model, specs, kind


def main(source):
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE_HASH:
        raise ValueError('The ABB file is not the verified 2026 edition')
    root = ROOT / 'app/data'
    prices = root / 'supplier_pricebooks.json'
    validation = root / 'abb_selected_pricebook_validation.json'
    data, report = read(prices), read(validation)
    initial = [r for r in data['items'] if r['brand'] == 'ABB' and not r['id'].startswith('abb-occurrence:')]
    assert len(initial) == 4437 and all(r['source_sha256'] == SOURCE_HASH and r['vat_status'] == 'excluded' for r in initial)
    covered = Counter((r['source_page'], r['sku'], r['price']) for r in initial)
    archive = ROOT / 'storage/catalog-pricebooks/backups/abb-before-source-row-completion.json'
    if not archive.exists():
        write(archive, initial)

    results = []
    with pymupdf.open(source) as doc:
        assert len(doc) == 218
        for n, page in enumerate(doc, 1):
            lines = page.get_text(sort=True).splitlines()
            for row in (r for r in initial if r['source_page'] == n):
                assert any(row['sku'] in line and row['price'] in {int(a.replace(',', '')) for a in AMOUNT.findall(line)}
                           for line in lines), (n, row['sku'])
            if n not in EXPECTED_BY_PAGE:
                continue
            for index, line in enumerate(lines, 1):
                seen = set()
                for slot, match in enumerate(ORDER_PRICE.finditer(line)):
                    code, amount = match.groups()
                    price = int(amount.replace(',', ''))
                    key = (n, code, price)
                    if key in seen:
                        continue  # Two equal cells on one line refer to the same printed configuration.
                    seen.add(key)
                    if covered[key]:
                        covered[key] -= 1
                        continue
                    prefix = line[:match.start(1)]
                    model, specs, kind = equipment_metadata(n, code, prefix, slot)
                    assert model and price > 0
                    specs['Chi tiết theo PDF'] = ' '.join(prefix.split())
                    row_id = hashlib.sha256(f'{SOURCE_HASH}:{n}:{index}:{slot}'.encode()).hexdigest()[:24]
                    results.append({
                        'id': f'abb-occurrence:{row_id}', 'brand': 'ABB', 'sku': code, 'name': model, 'item_name': model,
                        'category': kind, 'group': GROUPS[n], 'source_page': n, 'source_line': index,
                        'source_kind': 'supplier_pricebook', 'source_url': initial[0]['source_url'],
                        'source_sha256': SOURCE_HASH, 'source_label': 'ABB Việt Nam 2026', 'edition': '2026',
                        'checked_at': datetime.now(timezone.utc).isoformat(), 'price': price, 'currency': 'VND',
                        'vat_status': 'excluded', 'specifications': specs,
                        'columns': ['Tên hàng', 'Mã đặt hàng', 'Chi tiết theo PDF', 'Đơn giá chưa VAT (VNĐ)'],
                        'cells': [model, code, specs['Chi tiết theo PDF'], f'{price:,}'],
                    })
    assert Counter(r['source_page'] for r in results) == EXPECTED_BY_PAGE
    abb_rows = initial + results
    assert len({r['id'] for r in abb_rows}) == len(abb_rows)
    others = [r for r in data['items'] if r['brand'] != 'ABB']
    data['items'] = others + abb_rows
    model_index = {}
    for row in abb_rows:
        model_index.setdefault(row['item_name'], []).append(row['id'])
    data['manufacturers']['ABB'] = {'models': model_index, 'edition': '2026'}
    write(prices, data)
    publish_authority('ABB', abb_rows, SOURCE_HASH, None)
    report.update(verified_price_rows=len(abb_rows), price_parity=True, selected_pdf_supplement={
        'added_count': len(results), 'counts_by_page': EXPECTED_BY_PAGE,
        'rows': [{key: row[key] for key in ('id', 'sku', 'source_page', 'source_line', 'price')} for row in results],
    })
    write(validation, report)
    print(f'ABB {len(abb_rows)} source prices, including {len(results)} recovered rows.')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
