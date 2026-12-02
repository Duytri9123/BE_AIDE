"""Recheck the selected ABB 2026 edition and publish reviewed product photographs.

Layout-specific refresh, deliberately rejects another PDF revision. Never treats
weights as prices or manufactures CAD from a product photograph.
"""
import argparse
import collections
import copy
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SOURCE_HASH = '9b7c551100d713cd945b0485efeb207387bb547e49de979ae4b8232bc9c62f05'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def write(path, data):
    pending = path.with_suffix(path.suffix + '.tmp')
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    pending.replace(path)


def image_job(row):
    p = row['source_page']; spec = row['specifications']; name = row['item_name']
    poles = spec.get('Số cực'); family = spec.get('Họ thiết bị')
    # These windows were visually reviewed, including tiled images on p143.
    if p == 28 and family == 'A1' and poles in ('1P', '2P'):
        return ('formula-a1-' + poles, p, (38, 300, 111, 436) if poles == '1P' else (37, 494, 111, 637))
    if p == 30 and family == 'A1' and poles in ('3P', '4P'):
        return ('formula-a1-' + poles, p, (40, 440, 116, 547) if poles == '3P' else (40, 685, 124, 783))
    if p == 39 and family == 'XT4' and poles == '3P':
        return ('tmax-xt4-3P', p, (32, 435, 109, 540))
    if p in (141, 142, 143, 144, 145, 146, 147, 148) and poles in ('1P', '2P', '3P', '4P'):
        windows = {
            141: [(33,291,121,382),(33,398,121,490),(33,524,121,616),(33,641,121,729)],
            142: [(49,289,104,397),(45,422,108,548),(42,549,112,644),(39,671,114,775)],
            143: [(48,285,96,372),(48,378,101,498),(43,507,118,604),(43,619,134,727)],
            144: [(36,280,100,383),(31,382,117,491),(32,483,126,597),(28,592,135,705)],
            145: [(35,285,106,385),(33,383,128,503),(27,488,150,611),(35,609,158,721)],
            146: [(33,282,104,377),(36,406,128,509),(32,542,132,638),(34,671,158,774)],
            147: [(31,282,117,381),(31,382,132,481),(34,483,126,577),(37,590,146,684)],
            148: [(44,284,100,379),(44,389,121,491),(43,496,127,598),(42,605,129,699)],
        }
        return (f'page-{p}-{poles}', p, windows[p][int(poles[0])-1])
    if p == 149 and family in ('FH202','F202','FH204','F204') and poles in ('2P','4P'):
        return ('rccb-' + poles, p, (41,303,98,410) if poles == '2P' else (42,490,117,585))
    if p == 150 and name.startswith(('DS201L ', 'DS201 ')):
        is_l = name.startswith('DS201L ')
        return ('ds201l' if is_l else 'ds201', p, (42,299,108,409) if is_l else (41,489,108,598))


def main(source):
    assert hashlib.sha256(source.read_bytes()).hexdigest() == SOURCE_HASH, 'Unreviewed PDF edition'
    doc = pymupdf.open(source); assert len(doc) == 218
    target = ROOT/'app/data/supplier_pricebooks.json'; data = read(target)
    before_other = copy.deepcopy([r for r in data['items'] if r['brand'] != 'ABB'])
    rows = [r for r in data['items'] if r['brand'] == 'ABB']
    texts = {n:doc[n-1].get_text(sort=True) for n in {r['source_page'] for r in rows}}
    previous_path=ROOT/'app/data/abb_selected_pricebook_validation.json'
    previous=read(previous_path) if previous_path.exists() else {}
    checked = datetime.now(timezone.utc).isoformat(); accepted=[]; rejected=previous.get('excluded_non_price_rows',[]); assets={}; changes=[]
    asset_dir = ROOT/'storage/catalog-images/abb'; asset_dir.mkdir(parents=True, exist_ok=True)
    for row in rows:
        n = row['source_page']; lines = texts[n].splitlines()
        if n in (123,124):
            assert row['sku'] in texts[n] and 'Trọng' in texts[n] and 'kg' in texts[n]
            if not any(x['row']['id']==row['id'] for x in rejected):
                rejected.append({'row':row,'reason':'Weight in kg, not a VND price; source table has no price column'})
            continue
        quotes=[int(v.replace(',','')) for line in lines if row['sku'] in line
                for v in re.findall(r'\d{1,3}(?:,\d{3})+',line)]
        assert row['price'] in quotes, (row['sku'], n, row['price'], quotes)
        assert row.get('source_sha256',SOURCE_HASH) == SOURCE_HASH
        row['source_sha256']=SOURCE_HASH
        row['source_url']='https://library.e.abb.com/public/8fa0d161aec14871ae110caa57108c49/9AKK108472A7059_vi_B_EL%20Vietnam%20Master%20price%20list%202026%20%28VIE%29.pdf'
        row['vat_status']='excluded'
        row['checked_at']=checked
        # Remove the old unrelated XT/AX/etc placeholders, including on sockets.
        if row.get('image_url') in {f'/catalog-images/abb/{s}.svg' for s in ('mccb_xt','mcb_sh200','contactor_ax','relay_ta')}:
            row.pop('image_url',None)
        if 144 <= n <= 148:
            m = re.search(r'\b(S(?:H80|80|30|20)[1-4][A-Z]*-C\d+(?:UC)?)\b', row['item_name'])
            assert m, row['item_name']
            model = m[1]; pole = re.search(r'(?:SH80|S80|S30|S20)([1-4])',model)[1]+'P'
            row['item_name']=row['name']=model
            row['category']='MCB'; row['group']='MCB · '+model.split('-')[0][:-1]
            row['specifications'].update({'Mã đặt hàng':row['sku'],'Số cực':pole,'In (A)':re.search(r'-C(\d+)',model)[1]})
            row['columns']=['Tên hàng','Mã đặt hàng','Số cực','In (A)','Giá bán']
            row['cells']=[model,row['sku'],pole,row['specifications']['In (A)'],f"{row['price']:,}"]
            changes.append(row['id'])
        job = image_job(row)
        if job:
            key,page,window=job; path=asset_dir/(key+'.png')
            if key not in assets:
                doc[page-1].get_pixmap(matrix=pymupdf.Matrix(3,3),clip=pymupdf.Rect(window),alpha=False).save(path)
                assets[key]={'page':page,'window':window,'path':str(path.relative_to(ROOT)), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
                frontend=ROOT.parent/'AIDE/packages/cad-viewer-example'
                for folder in (frontend/'public/catalog-images/abb',frontend/'dist/catalog-images/abb'):
                    if folder.parent.exists():
                        folder.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,folder/path.name)
            row['image_url']='/catalog-images/abb/'+key+'.png'
            row['image_evidence']={'source_sha256':SOURCE_HASH,'source_page':page,'scope':'Illustration of the printed product family and pole count; markings may vary by configuration'}
        accepted.append(row)
    assert len({r['id'] for r in accepted})==len(accepted)
    replacement={r['id']:r for r in accepted}
    data['items']=[replacement[r['id']] if r['brand']=='ABB' else r for r in data['items']
                   if r['brand']!='ABB' or r['id'] in replacement]
    assert [r for r in data['items'] if r['brand']!='ABB']==before_other
    data['manufacturers']['ABB']={'models':{}}
    for r in accepted:data['manufacturers']['ABB']['models'].setdefault(r['item_name'],[]).append(r['id'])
    storage=ROOT/'storage/catalog-pricebooks/abb-2026.pdf'
    if source.resolve()!=storage.resolve():shutil.copyfile(source,storage)
    write(target,data)
    from app.services.pricebook_authority import publish_authority
    publish_authority('ABB',accepted,SOURCE_HASH,None)
    report={'checked_at':checked,'source_sha256':SOURCE_HASH,'pages':len(doc),'verified_price_rows':len(accepted),
            'price_parity':True,'vat_status':'excluded','effective_date':None,'other_manufacturers_unchanged':True,
            'excluded_non_price_rows':rejected,'normalized_mcb_rows':changes,'images':assets,
            'rows_with_reviewed_images':sum(bool(r.get('image_url')) for r in accepted)}
    for key in ('cad','selected_source_cleanup'):
        if previous.get(key):report[key]=previous[key]
    write(ROOT/'app/data/abb_selected_pricebook_validation.json',report)
    print(json.dumps({k:v for k,v in report.items() if k not in ('images','excluded_non_price_rows','normalized_mcb_rows')},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('source',type=Path);main(parser.parse_args().source)
