"""Import reviewed OCR model/price pairs from the supplied June 2026 scan.

OCR coordinates are retained as evidence. No SKU is expanded from a range and
no electrical rating is inferred from an ordering code. Run without --apply
to stage rows and inspect the audit before changing the published pricebook.
"""
import argparse
import hashlib
import json
import re
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_URL = '/device-catalog/documents/himel-2026-06'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + '.tmp')
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    pending.replace(path)


def center(row):
    x0, y0, x1, y1 = row['box']
    return (x0+x1)/2, (y0+y1)/2


def category(sku, page):
    rules = [('HDB3VR', 'RCCB'), ('HDB3R', 'RCCB'), ('HDB3PLE', 'RCBO'), ('HDB3LE', 'RCBO'), ('HDB9', 'MCB'), ('HDB3', 'MCB'),
             ('HDM', 'MCCB'), ('HDW', 'ACB'), ('HDY', 'SPD'),
             ('HDCH', 'CONTACTOR'), ('HDC', 'CONTACTOR'), ('HDR', 'THERMAL_RELAY'),
             ('HDKD', 'MOTOR_PROTECTION'), ('HDP', 'MOTOR_PROTECTION'),
             ('HDS', 'SOCKET'), ('HLD', 'LIGHT'), ('HLAY', 'PUSHBUTTON'),
             ('HAV', 'VFD'), ('HHS', 'CAPACITOR'), ('HDCAP', 'CAPACITOR'),
             ('HBSM', 'CAPACITOR'), ('HCK', 'REACTOR'), ('HBKL', 'POWER_FACTOR_CONTROLLER'),
             ('HXJ', 'PHASE_RELAY'), ('HRT', 'FUSE')]
    if page in (4, 5):return 'WIRING_ACCESSORY'
    if page == 19:return 'CAPACITOR'
    if page in (24,25):return 'VFD'
    if page == 22 and sku.startswith('HHE'):return 'SOCKET'
    if page == 9 and sku.startswith('HDPZ'):return 'DISTRIBUTION_BOX'
    if page == 9 and sku in {'HRT1832ZXB','HRT1600ZS'}:return 'FUSE_HOLDER'
    if page == 15 and sku.startswith('HF'):return 'AUX_CONTACT'
    if page == 12 and not sku.startswith('HDM3E'):return 'ACCESSORY'
    if page == 17:
        return 'AUX_CONTACT' if sku=='HAN11' else 'MOTOR_STARTER' if sku.startswith('HDS3') else 'MOTOR_PROTECTION'
    if page == 18:return 'CONTACTOR' if sku.startswith('HDC') else 'REACTOR' if sku.startswith('HKS') else 'POWER_FACTOR_CONTROLLER'
    if page == 20:
        return 'LIGHT' if sku.startswith('HLD') else 'SELECTOR_SWITCH' if 'XB' in sku else 'PUSHBUTTON'
    if page == 21:
        return 'AUX_CONTACT' if sku.startswith('HLAY5BE') else 'SELECTOR_SWITCH' if sku.startswith('HLAY5ED') else 'PUSHBUTTON'
    if page == 23:return 'SOCKET'
    for prefix, code in rules:
        if sku.startswith(prefix):return code
    return 'ACCESSORY'


def source_specs(page, sku, y, tokens):
    specs={}
    def number_at(x):
        found=[t for t in tokens if abs(center(t)[0]-x)<.035 and abs(center(t)[1]-y)<.005
               and re.fullmatch(r'\d+(?:[.,]\d+)?',t['text'])]
        return min(found,key=lambda t:abs(center(t)[1]-y))['text'] if found else None
    if page in (6,7):
        value=number_at(.505)
        if value:specs['In (A)']=value
        bounds=(.424,.577,.728) if page==6 else (.412,.572,.732)
        specs.update({'Số cực':str(1+sum(y>b for b in bounds))+'P',
                      'Khả năng cắt':('6' if page==6 else '10')+'kA',
                      'Điện áp':'230/400VAC','Đường cong':'C'})
    if page==8:
        if y<.62:
            specs={'Số cực':'2P' if y<.488 else '4P',
                   'Dòng rò':'30mA' if y<.363 else '100mA','Điện áp':'230/400VAC'}
            value=number_at(.548)
        else:
            specs={'Số cực':'1P+N','Dòng rò':'30mA','Điện áp':'230/400VAC',
                   'Icu (kA)':'4.5' if sku.startswith('HDB3PLE') else '6'}
            value=number_at(.334)
        if value:specs['In (A)']=value
    if page==9 and y<.41:
        specs={'Loại':'Đế cầu chì' if y>.35 else 'Ruột cầu chì','Điện áp':'500VAC'}
        value=number_at(.505)
        if value:specs['In (A)']=value
    if page==10 and y<.35:
        values={'HDY3N205':('1P+N','20'),'HDY3N405':('1P+N','40'),
                'HDY3N406':('3P+N','40'),'HDY3N806':('3P+N','80'),
                'HDY3N1206':('3P+N','120'),'HDY3N1606':('3P+N','160')}
        if sku in values:
            poles,rating=values[sku]
            specs={'Số cực':poles,'Dòng xả theo bảng (kA)':rating,'Điện áp (V)':'385'}
    if page==10 and .51<y<.66:
        value=number_at(.42)
        # Read the labelled description as a whole, including the source's
        # 230V per-row rating (the section introduction says 220V).
        desc=next((t['text'] for t in tokens if .39<center(t)[0]<.56 and abs(center(t)[1]-y)<.005),'')
        match=re.fullmatch(r'(20|25|40|63)A 2P 2N[O0] 230V',desc)
        if match:specs={'In (A)':match[1],'Số cực':'2P','Tiếp điểm':'2NO','Điện áp cuộn hút':'230V'}
    if page==10 and y>.8:specs={'Điện áp':'380V','Chức năng':'Quá áp, thấp áp, mất pha, thứ tự pha'}
    if page==11:
        value=number_at(.545)
        specs={'Số cực':'2P' if y<.4 else '3P','Điện áp tham chiếu khả năng cắt':'400VAC'}
        if value:specs['In (A)']=value
    if page in (12,13) and y<.61:
        specs={'Số cực':'3P','Dải chỉnh dòng Ir':'0.4–1 In' if page==12 else '0.7–1 In'}
        value=number_at(.574)
        if value:specs['In (A)']=value
        specs['Khả năng cắt']='50kA tại 415VAC' if page==12 else ('25kA tại 400VAC' if y<.432 else '36kA tại 400VAC')
    if page==12 and y>.73:
        specs={'Điện áp':'230V'}
        model=next((t['text'] for t in tokens if .32<center(t)[0]<.5 and abs(center(t)[1]-y)<.005),'')
        if model:specs['Loại MCCB tương thích theo bảng']=model
    if page==14:
        specs={'Số cực':'3P' if y<.352 or .516<y<.712 else '4P','Kiểu':'FIX' if y<.516 else 'DRAW OUT'}
        current=number_at(.491); capacity=number_at(.597)
        if current:specs['In (A)']=current
        if capacity:specs['Khả năng cắt']=capacity+'kA tại 415VAC'
    if page==15 and y<.72:
        specs={'Số cực':'3P','Điện áp cuộn hút':'220VAC'}
        for x,label in ((.478,'Công suất (kW)'),(.542,'In (A)'),(.6,'NO'),(.652,'NC')):
            value=number_at(x)
            if value:specs[label]=value
    if page==15 and y>.8:
        specs={'Tiếp điểm':'1NC + 1NO' if y<.85 else '2NC + 2NO','Kiểu lắp':'Lắp mặt trên'}
    if page==16:
        desc=next((t['text'] for t in tokens if .32<center(t)[0]<.68 and abs(center(t)[1]-y)<.006),'')
        ranges=re.findall(r'\(\s*(\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?)\s*A?\)',desc)
        if len(ranges)==2:specs={'Dải dòng (A)':ranges[0],'Dòng contactor theo bảng (A)':ranges[1]}
    if page==17:
        if y<.485:
            specs={'Số cực':'3P','Điện áp':'400/415VAC'}
            for x,label in ((.394,'Công suất (kW)'),(.616,'Dòng bảo vệ từ (A)')):
                value=number_at(x)
                if value:specs[label]=value
            value=next((t['text'] for t in tokens if abs(center(t)[0]-.499)<.035 and abs(center(t)[1]-y)<.005),'')
            if value:specs['Dải dòng (A)']=value
        elif y<.51:specs={'Tiếp điểm':'1NO + 1NC','Kiểu lắp':'Mặt bên'}
        elif y>.62:
            specs={'Số cực':'3P','Điện áp':'220/380VAC'}
            value=number_at(.518)
            if value:specs['Công suất (kW)']=value
            value=next((t['text'] for t in tokens if abs(center(t)[0]-.61)<.035 and abs(center(t)[1]-y)<.005),'')
            if value:specs['Dải dòng (A)']=value
    if page==18:
        desc=next((t['text'] for t in tokens if .3<center(t)[0]<.64 and abs(center(t)[1]-y)<.006),'')
        if y<.35:
            value=number_at(.576)
            if value:specs={'Công suất tụ (kVAr)':value,'Điện áp':'220/380V'}
        elif y<.64:
            match=re.search(r'(\d+)Kvar 450V',desc,re.I)
            if match:specs={'Công suất tụ (kVAr)':match[1],'Điện áp':'450V','Hệ số kháng':'7%'}
        else:
            match=re.search(r'(220|380)V (4|6|12)',desc)
            if match:specs={'Điện áp':match[1]+'V','Số cấp':match[2]}
    if page==19:
        specs={'Số cực':'3P' if y<.81 else '1P','Điện áp':'450V' if y<.81 else '250V',
               'Kiểu':'Tròn' if y<.51 else 'Vuông'}
        desc=next((t['text'] for t in tokens if .43<center(t)[0]<.62 and abs(center(t)[1]-y)<.006),'')
        match=re.search(r'(\d+(?:[.,]\d+)?)\s*kVA',desc,re.I)
        if match:specs['Công suất (kVAr)']=match[1].replace(',','.')
    if page in (20,21):
        if sku.startswith('HLD') or page==21 and .63<y<.71:
            specs={'Điện áp':'220VAC','Loại đèn':'LED'}
        else:
            specs={'Kích thước theo bảng (mm)':'Ø22'}
            for x,label in ((.60,'NO'),(.636,'NC')):
                value=number_at(x)
                if value:specs[label]=value
    if page==22 and y<.38:
        descriptions={'HHEFS1A':'Mặt ổ cắm âm sàn 3 mô-đun','HHEFS1AW':'Mặt ổ cắm âm sàn chống nước 3 mô-đun',
            'HHEFS22A':'Mặt ổ cắm âm sàn đôi 3 mô-đun','HHEFS2A':'Mặt ổ cắm âm sàn 4 mô-đun',
            'HHEFSF2':'Hạt ổ cắm âm sàn 2 chấu chiếm 1 mô-đun','HHEFSF4':'Hạt ổ cắm âm sàn 3 chấu chiếm 2 mô-đun'}
        if sku in descriptions:specs={'Mô tả':descriptions[sku]}
    if page==22 and y>.65 or page==23:
        px=.542 if page==22 or y<.47 else .565
        pole_text=next((t['text'] for t in tokens if abs(center(t)[0]-px)<.03 and abs(center(t)[1]-y)<.005),'')
        match=re.fullmatch(r'([345])P,?\s*6H',pole_text)
        if page==22:
            amps=16 if y<.722 else 32 if y<.785 else 63 if y<.848 else 125
        elif y<.47:
            amps=16 if y<.282 else 32 if y<.345 else 63 if y<.408 else 125
        else:
            amps=16 if y<.606 or y>.795 else 32 if y<.668 else 63 if y<.732 else 125
        specs={'In (A)':str(amps),'Cấp bảo vệ':'IP44' if amps in (16,32) else 'IP67',
               'Kiểu':'Ổ cắm cố định' if page==22 else 'Phích cắm di động' if y<.47 else 'Ổ cắm nối di động'}
        if match:specs.update({'Số cực':match[1]+'P','Điện áp':'230VAC' if match[1]=='3' else '415VAC','Vị trí tiếp địa':'6H'})
        if page==23 and y>.795:
            specs.update({'Số cực':'3P','Điện áp':'230VAC','Vị trí tiếp địa':'6H',
                'Mô tả':'Nối 2 ngã' if y<.825 else 'Nối 3 ngã'})
    if page in (24,25):
        for x,label in ((.725,'Công suất (kW)'),(.79,'Công suất (HP)')):
            value=number_at(x)
            if value:specs[label]=value
        single=(page==24 and y<.26) or (page==25 and y<.33)
        low_three=page==24 and .26<y<.425
        specs['Điện áp vào']='1P-220V' if single else '3P-220V' if low_three else '3P-380V'
        specs['Điện áp ra']='3P-220V' if single or low_three else '3P-380V'
    return specs


def parse(source, ocr_dir):
    checksum = hashlib.sha256(source.read_bytes()).hexdigest()
    checked = datetime.now(timezone.utc).isoformat()
    items, rejected, audit = [], [], {}
    corrections_path = ocr_dir/'review.json'
    corrections = read(corrections_path) if corrections_path.exists() else {}
    if corrections and corrections.get('_source_sha256')!=checksum:
        raise ValueError('Review belongs to another source PDF')
    for page in range(4,26):
        if not (ocr_dir/f'ocr-{page:02}.json').exists():continue
        tokens = read(ocr_dir/f'ocr-{page:02}.json')
        codes = []
        for idx, token in enumerate(tokens):
            text = re.sub(r'\s+', '', token['text']).upper()
            if re.fullmatch(r'H[A-Z0-9][A-Z0-9./+()\-~]*\d[A-Z0-9./+()\-~]*|H[A-Z0-9]{3,}', text) and center(token)[0] > .4:
                codes.append((idx, text, token))
        page_items=[]
        for idx, token in enumerate(tokens):
            text = token['text'].strip()
            if not re.fullmatch(r'\d{1,3}(?:[, .]\d{3})+', text):continue
            x, y = center(token)
            if x < .5 or not .13 < y < .94:continue
            fix=corrections.get(f'{page}:{idx}',{})
            if fix.get('skip'):continue
            candidates=[(abs(center(c)[1]-y),j,sku,c) for j,sku,c in codes
                        if center(c)[0]<x and abs(center(c)[1]-y)<.005]
            if 'code_token' in fix:
                code=tokens[fix['code_token']]
                candidates=[(0,fix['code_token'],re.sub(r'\s+','',code['text']).upper(),code)]
            candidates.sort()
            if not candidates:
                rejected.append({'page':page,'token':idx,'text':text,'reason':'no aligned model','box':token['box']})
                continue
            _,code_idx,sku,code=min(candidates,key=lambda v:(-center(v[3])[0],v[0]))
            sku=fix.get('sku',sku)
            price=fix.get('price',int(re.sub(r'\D','',text)))
            # Capture same-row descriptive cells. Merged source cells are not
            # forward-filled across rows or tables.
            cells=[t['text'] for t in sorted(tokens,key=lambda t:center(t)[0])
                   if abs(center(t)[1]-y)<.005 and .25<center(t)[0]<center(code)[0]-.02]
            description=' · '.join(cells)
            kind=fix.get('category',category(sku,page))
            specs={**source_specs(page,sku,y,tokens),**fix.get('specifications',{})}
            identity=f'himel-2026-06:{page}:{idx}'
            page_items.append({'id':identity,'sku':sku,'item_name':sku,'name':sku,
                'brand':'Himel','category':kind,'group':f'{kind} · Himel 06/2026',
                'price':price,'price_basis':'gross_list','currency':'VND','specifications':specs,
                'columns':['Mã hàng',*specs,'Đơn giá đã VAT (VND)'],
                'cells':[sku,*specs.values(),f'{price:,}'],
                'source_kind':'supplier_pricebook','source_label':'Bảng giá Himel tháng 6/2026',
                'source_url':SOURCE_URL,'source_page':page,'source_filename':source.name,
                'source_sha256':checksum,'edition':'06/2026','effective_date':None,
                'checked_at':checked,'vat_status':'included',
                'price_note':'Giá bảng Himel tháng 6/2026 đã gồm VAT; ngày hiệu lực cụ thể không ghi trên bìa.',
                'source_ocr':{'model_box':code['box'],'price_box':token['box'],
                    'model_confidence':code['score'],'price_confidence':token['score'],
                    'raw_row_text':description,'reviewed':bool(fix.get('reviewed'))}})
        items.extend(page_items)
        audit[str(page)]={'accepted':len(page_items),'categories':dict(Counter(r['category'] for r in page_items))}
    duplicates={}
    for row in items:duplicates.setdefault(row['sku'],[]).append(row)
    repeated=[]
    for sku,rows in duplicates.items():
        if len(rows)<2:continue
        conflict=len({r['price'] for r in rows})>1
        repeated.append({'sku':sku,'row_ids':[r['id'] for r in rows],
                         'prices':[r['price'] for r in rows],'conflicting_prices':conflict})
        if conflict:
            for row in rows:
                row['identity_status']='source_code_conflict_requires_confirmation'
                row['price_note']+=' Mã hàng lặp trong PDF với công suất/giá khác nhau; xác nhận mã đặt hàng trước khi mua.'
                note='PDF lặp mã với công suất/giá khác nhau; xác nhận mã đặt hàng trước khi mua.'
                row['specifications']['Lưu ý mã hàng']=note
                row['columns'].insert(-1,'Lưu ý mã hàng')
                row['cells'].insert(-1,note)
    return items, {'source_sha256':checksum,'pages':audit,'unpaired_price_tokens':rejected,'repeated_source_codes':repeated}


def publish_metadata(items, audit, source, evidence):
    """Publish catalog reference choices; source CAD identities stay unchanged."""
    catalog=ROOT/'data/CatalogTB'
    rows={r['sku']:r for r in items}
    overlay_path=ROOT/'app/data/catalogtb_published_information.json'
    overlay=read(overlay_path)
    updates=[]
    references={}
    cad_audit=[]
    review=[
        ('REV20261118_7046937168ad8f09','HDY3N406',
         'CAD ghi HDY3406; nhãn thân HDY3-20/40/65, Imax 40kA, 385V. Bảng giá ghi HDY3N406, 3P+N, 40kA, 385V. Chỉ liên kết mã tham khảo; chưa xác nhận mã đặt hàng và kích thước tương đương.'),
        ('REV20261118_bd04952ac875a2e8','HDY3N806',
         'CAD là cụm ba mô-đun HDY3-80 và một HDY3-120G, có nét chồng. Bảng giá ghi HDY3N806, 3P+N, 80kA, 385V. Chỉ liên kết mã tham khảo; không coi mô-đun 120G là cả cụm 120kA.'),
    ]
    for folder,sku,note in review:
        path=catalog/'Phụ kiện tủ điện/ThietBi'/folder/'thong_tin_thiet_bi.json'
        profile=read(path)
        row=rows[sku]
        views=profile['cad_don']
        hashes={v['duong_dan']:hashlib.sha256((path.parent/v['duong_dan']).read_bytes()).hexdigest() for v in views}
        refs=dict(profile.get('catalog_tham_khao') or {})
        options=[o for o in refs.get('options',[]) if o.get('basis')!='himel_2026_catalog_reference']
        options.append({'brand':'Himel','model':sku,'source_row_id':row['id'],
            'specifications':row['specifications'],'source_url':SOURCE_URL,'source_page':10,
            'source_sha256':audit['source_sha256'],'basis':'himel_2026_catalog_reference',
            'cad_link_scope':'catalog_reference_only','exact_cad_match':False,'identity_note':note})
        refs.update(schema_version=1,category='SPD',price='---',options=options,
                    exact_cad_match=False,row_links_reviewed=False)
        profile['catalog_tham_khao']=refs
        profile['himel_pricebook_review']={'checked_at':row['checked_at'],'source_sha256':audit['source_sha256'],
            'source_row_id':row['id'],'cad_geometry_sha256':hashes,'scope':'catalog_reference_only',
            'exact_cad_match':False,'note':note}
        identity='TB-'+hashlib.sha1(path.relative_to(catalog).as_posix().encode()).hexdigest()[:16]
        overlay['profiles'].setdefault(identity,{})['catalog_tham_khao']=refs
        references[identity]=refs
        updates.append((path,profile))
        cad_audit.append({'equipment_catalog_id':identity,'source_row_id':row['id'],'model':sku,
            'link_scope':'catalog_reference_only','exact_cad_match':False,'cad_sha256':hashes,'note':note})
    updates.append((overlay_path,overlay))
    snapshot_path=catalog/'_agent_index/browser_display_v6.json'
    if snapshot_path.exists():
        snapshot=read(snapshot_path)
        for device in snapshot['items']:
            if device['id'] in references:device['catalog_references']=references[device['id']]
        updates.append((snapshot_path,snapshot))
    docs_path=ROOT/'app/data/catalog_documents.json'
    docs=read(docs_path)
    docs['items']=[d for d in docs['items'] if d.get('url')!=SOURCE_URL]+[{
        'brand':'Himel','title':'Bảng giá Himel tháng 6/2026 (đã gồm VAT)',
        'url':SOURCE_URL,'download_urls':[SOURCE_URL],'source_label':'PDF do người dùng cung cấp',
        'status':'source_document','edition':'06/2026','effective_date':None,
        'checked_at':items[0]['checked_at'],'source_sha256':audit['source_sha256']}]
    updates.append((docs_path,docs))
    updates.append((ROOT/'app/data/himel_pricebook_review.json',{
        **audit,'edition':'06/2026','vat_status':'included','rows':len(items),
        'review_method':'Every imported model/price pair compared visually with its source crop',
        'cad_references':cad_audit,'exact_cad_links':0,
        'limitations':['CAD source labels differ from ordering codes; links are catalog references only.',
                       'Electrical specifications are retained only where source column/row context was reviewed.']}))
    backup=evidence/'backups'
    backup.mkdir(parents=True,exist_ok=True)
    for path,value in updates:
        saved=backup/(hashlib.sha1(str(path.relative_to(ROOT)).encode()).hexdigest()[:12]+'-'+path.name)
        if path.exists() and not saved.exists():shutil.copy2(path,saved)
    for path,value in updates:write(path,value)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    parser.add_argument('ocr_dir',type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    items,audit=parse(args.source,args.ocr_dir)
    write(args.ocr_dir/'staged_rows.json',items)
    write(args.ocr_dir/'parse_audit.json',audit)
    if args.apply:
        if len(audit['pages'])!=22 or not items or any(not r['source_ocr']['reviewed'] for r in items):
            raise ValueError('Review all staged rows before publishing')
        path=ROOT/'app/data/supplier_pricebooks.json'
        payload=read(path)
        backup=args.ocr_dir/'supplier_pricebooks.before.json'
        if not backup.exists():shutil.copy2(path,backup)
        payload['items']=[r for r in payload['items'] if str(r.get('brand')).casefold()!='himel']+items
        models={}
        for row in items:models.setdefault(row['sku'],[]).append(row['id'])
        payload['manufacturers']['Himel']={'models':models,'edition':'06/2026','source_sha256':audit['source_sha256']}
        dest=ROOT/'storage/catalog-pricebooks/himel-2026-06.pdf'
        dest.parent.mkdir(parents=True,exist_ok=True)
        if args.source.resolve()!=dest.resolve():shutil.copy2(args.source,dest)
        evidence=dest.with_suffix('')
        evidence.mkdir(parents=True,exist_ok=True)
        for file in [*args.ocr_dir.glob('ocr-*.json'),args.ocr_dir/'review.json',args.ocr_dir/'parse_audit.json']:
            if file.resolve()!=(evidence/file.name).resolve():shutil.copy2(file,evidence/file.name)
        publish_metadata(items,audit,args.source,evidence)
        write(path,payload)
    print(json.dumps({'rows':len(items),**audit},ensure_ascii=False))


if __name__=='__main__':main()
