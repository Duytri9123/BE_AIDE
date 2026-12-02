"""Transcribe the priced rows from the reviewed TECO April 2026 PDF."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.replace_pdf_pricebooks import Book, DEALER, ROOT, publish, source_item, write

BOOK = Book('TECO', 'TECO-04-2026.pdf', DEALER + '2026/09/TECO-04-2026.pdf',
            '04/2026', 4, 'included', 10, '2026-04-01', vat_page=2)
SHA = '7a5cbc89e10bf48ae06216fd3cbe57da1c0a326217343295cfdb14ff5126dd49'
TBX_IMAGES = (
    (3, (43, 111, 87, 165)), (6, (42, 180, 84, 231)), (8, (41, 234, 89, 293)),
    (10, (43, 288, 90, 339)), (12, (44, 337, 85, 387)), (14, (44, 386, 85, 437)),
    (16, (43, 440, 89, 492)), (18, (43, 489, 84, 539)), (20, (44, 538, 84, 589)),
)

# Model, printed rating or compatibility, and price in VND. The call-for-price
# icons and the technical-only tables on page 3 have no listed amount.
TABLES = (
    (2, 'MCCB · TBX', 'MCCB', """
TBX-63|16-20-25-32-40 / 50-63A · 10 kA|847000
TBX-63L|16-20-25-32-40 / 50-63A · 35 kA|932000
TBX-63M|16-20-25-32-40 / 50-63A · 50 kA|1092000
TBX-125|16-20-25-32-40 / 50-63-80-100-125A · 25 kA|1100000
TBX-125L|16-20-25-32-40 / 50-63-80-100-125A · 35 kA|1305000
TBX-125M|16-20-25-32-40 / 50-63-80-100-125A · 65 kA|1490000
TBX-250L|100-125-140-160 / 180-200-225-250A · 45 kA|1864000
TBX-250M|100-125-140-160 / 180-200-225-250A · 65 kA|2263000
TBX-400L|225-250-315 / 350-400A · 50 kA|5010000
TBX-400M|225-250-315 / 350-400A · 65 kA|5641000
TBX-630L|500-630A · 65 kA|7800000
TBX-630M|500-630A · 85 kA|8200000
TBX-800L|630-700-800A · 65 kA|9900000
TBX-800M|630-700-800A · 85 kA|11000000
TBX-400L|225-250-315 / 350-400A · 50 kA|5591000
TBX-400M|225-250-315 / 350-400A · 65 kA|6232000
TBX-630L|500-630A · 65 kA|9437000
TBX-630M|500-630A · 85 kA|10350000
TBX-800L|630-700-800A · 65 kA|11737000
TBX-800M|630-700-800A · 85 kA|13915000
"""),
    (2, 'MCCB điện tử', 'MCCB', """
TE-1600|800–1600A · 100 kA|112651000
BE-1600|800–1600A · 100 kA|65300000
"""),
    (2, 'MCB', 'MCB', """
TJ-636S 1P|6-10-16-20-25-32A · 6 kA|50000
TJ-636S 1P|40-50-63A · 6 kA|55000
TJ-636S 2P|6-10-16-20-25-32A · 6 kA|100000
TJ-636S 2P|40-50-63A · 6 kA|110000
TJ-636S 3P|6-10-16-20-25-32A · 6 kA|150000
TJ-636S 3P|40-50-63A · 6 kA|165000
TJ-6310S 1P|6-10-16-20-25-32A · 10 kA|58000
TJ-6310S 1P|40-50-63A · 10 kA|64000
TJ-6310S 2P|6-10-16-20-25-32A · 10 kA|116000
TJ-6310S 2P|40-50-63A · 10 kA|128000
TJ-6310S 3P|6-10-16-20-25-32A · 10 kA|174000
TJ-6310S 3P|40-50-63A · 10 kA|192000
TJ-6310S 4P|6-10-16-20-25-32A · 10 kA|203500
TJ-6310S 4P|40-50-63A · 10 kA|231000
TJ-100S 1P|80-100A · 10 kA|143000
TJ-100S 2P|80-100A · 10 kA|264000
TJ-100S 3P|80-100A · 10 kA|396000
TJ-100S 4P|80-100A · 10 kA|528000
"""),
    (2, 'CB chống giật', 'RCCB', """
RC-362 2P|25-32-40-63A · 2.5 kA|332000
RC-364 4P|25-32-40-63A · 2.5 kA|460000
RCBO 1P+N|16-20-25-32A · 6 kA|315000
"""),
    (2, 'MCCB · TVM1', 'MCCB', """
TVM1-1000|800–1000A · 85 kA|24962000
TVM1-1250|1000–1250A · 85 kA|28839000
"""),
    (3, 'Contactor AC 3 pha', 'CONTACTOR', """
CU-11|11A · 1a hoặc 1b|325000
CU-16|16A · 1a hoặc 1b|440000
CU-18|18A · 1a1b|545000
CU-22|22A · 1a1b|565000
CU-32R|32A · 1a1b|705000
CU-40|40A · 1a1b|1320000
CU-50R|50A · 2a2b|1600000
CU-65R|65A · 2a2b|1650000
CU-80|80A · 2a2b|2400000
CU-90|90A · 2a2b|3025000
CN-100R|100A · 2a2b|3200000
CN-125R|125A · 2a2b|3960000
CN-150R|150A · 2a2b|5190000
CN-180|180A · 2a2b|7465000
CN-220|220A · 2a2b|8500000
CN-300|300A · 2a2b|11720000
CN-400|400A · 2a2b|17000000
CN-500|500A · 2a2b|19300000
CN-630|630A · 2a2b|27830000
"""),
    (3, 'Tiếp điểm phụ', 'ACCESSORY', """
CNA-111SR|Bên hông · CU-11~CU-40 · 1a1b|145200
CNA-111BC|Bên hông · CN-100R~CN-300 · 1a1b|220000
CUA-2□□|Phía trên · CU-11~CU-90 · 1a1b/2a2b|121000
CUA-4□□|Phía trên · CU-11~CU-90 · 2a2b/4a/4b/1a3b/3a1b|180000
"""),
    (3, 'Khóa liên động', 'ACCESSORY', """
CI-18|CU-11~32R|88000
CI-35|CU-40~90|110000
CNI-100|CN-100R~300|165000
"""),
    (3, 'Đồng hồ đa năng', 'METER', """
TMM-320||9361000
TMM-20||13805000
"""),
    (3, 'Khởi động từ hộp', 'CONTACTOR', """
HUEB-11|RHU-10|620000
HUEB-16|RHU-10|760000
HUPB-18|RHU-10|1020000
HUB-32R|RHU-10|1500000
"""),
    (4, 'Rơ le nhiệt', 'OVERLOAD_RELAY', """
RHU-10/*1|0.25–0.4, 0.35–0.5, 0.45–0.63, 0.55–0.8, 0.75–1, 0.9–1.3, 1.1–1.6, 1.4–2, 1.8–2.5, 2.3–3.2, 2.9–4, 3.5–4.8, 4.5–6.3, 5.5–7.5, 7.2–10 A · CU-11/16/18/22/32R|295000
RHU-10/*1|9–12.5, 11.3–16, 15–20, 17.5–21.5, 21–25, 24.5–30, 29–36 A · CU-11/16/18/22/32R|387000
RHU-80/*2|17–25, 24.5–36, 35–47 A · CU-40|760000
RHU-80/*3|24.5–36, 34–47, 45–60 A · CU-50/65|910000
RHU-80/*3|58–75, 72–90 A · CU-90|1100000
RHN-300/K|87–120, 105–144A · CN-100R/125R|4720000
RHN-300/K|154–200, 175–240, 203–280, 246–336A · CN-150R/180/220/300|4900000
"""),
)


def main(folder, apply):
    source = folder / BOOK.filename
    if hashlib.sha256(source.read_bytes()).hexdigest() != SHA:
        raise ValueError('TECO PDF differs from the reviewed edition')
    checked = datetime.now(timezone.utc).isoformat()
    items = []
    for page, group, kind, text in TABLES:
        for line in text.strip().splitlines():
            model, detail, amount = line.split('|')
            specs = {'Thông số theo PDF': detail} if detail else {}
            row = source_item(BOOK, SHA, checked, page, f'visual:{len(items)}', model, model,
                              group, specs, f'{int(amount):,}')
            row['category'] = 'RCBO' if model.startswith('RCBO') else kind
            items.append(row)
    page_counts = Counter(row['source_page'] for row in items)
    assert page_counts == {2: 45, 3: 32, 4: 7}
    with pymupdf.open(source) as doc:
        assert len(doc) == BOOK.pages and BOOK.effective == '2026-04-01' and '01/04/2026' in doc[1].get_text()
        if apply:
            images = ROOT.parent / 'AIDE/packages/cad-viewer-example/public/catalog-images/pdf-teco'
            images.mkdir(parents=True, exist_ok=True)
            crops = [(f'tbx-{end}', window, start, end) for start, (end, window) in
                     zip((0, *(max_row for max_row, _ in TBX_IMAGES[:-1])), TBX_IMAGES, strict=True)]
            crops.append(('mcb-families', (381, 84, 512, 132), 22, 40))
            for name, rect, start, end in crops:
                doc[1].get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), clip=pymupdf.Rect(rect), alpha=False).save(
                    images / f'{name}.png')
                for row in items[start:end]:
                    row['image_url'] = f'/catalog-images/pdf-teco/{name}.png'
                    row['image_evidence'] = {'source_sha256': SHA, 'page': 2, 'scope': 'Product family photo'}
    report = {'brand': BOOK.brand, 'source': BOOK.url, 'sha256': SHA, 'rows': len(items),
              'with_photos': sum(bool(row.get('image_url')) for row in items), 'unresolved': [],
              'validation': 'Visual count of printed numeric price cells',
              'pages': [{'page': n, 'pdf_priced_cells': count, 'extracted_prices': count}
                        for n, count in sorted(page_counts.items())]}
    if apply:
        publish([(BOOK, items, report, source)], ROOT / 'storage/catalog-pricebooks')
    write(folder / 'teco-full-audit.json', report)
    print(f'TECO {len(items)} rows, {dict(page_counts)}')


if __name__ == '__main__':
    main(Path(sys.argv[1]), '--apply' in sys.argv[2:])
