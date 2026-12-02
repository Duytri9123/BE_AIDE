"""Bind existing reviewed ABB family CAD to verified order-code price rows."""
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.refresh_abb_selected_pricebook import read,write,SOURCE_HASH
from app.services.catalog_price_geometry_links import family_link
from app.services.catalog_product_sections import device_poles,pole_compatible
from app.services.price_row_cad_detail import row_configuration_digest,linked_cad_for_row


def main():
    cat=ROOT/'data/CatalogTB'
    snap_path=cat/'_agent_index/browser_display_v6.json'; snapshot=read(snap_path)
    other=copy.deepcopy([d for d in snapshot['items'] if d.get('brand')!='ABB'])
    devices={d['id']:d for d in snapshot['items'] if d.get('brand')=='ABB'}
    rows={r['id']:r for r in read(ROOT/'app/data/supplier_pricebooks.json')['items'] if r['brand']=='ABB'}
    overlay_path=ROOT/'app/data/catalogtb_published_information.json';overlay=read(overlay_path)
    result=[]; files={}; changed=[]
    for path in (cat/'ABB/ThietBi').glob('*/thong_tin_thiet_bi.json'):
        ident='TB-'+hashlib.sha1(path.relative_to(cat).as_posix().encode()).hexdigest()[:16]
        if ident not in devices:continue
        d=devices[ident];raw=read(path);refs=copy.deepcopy(d.get('catalog_references') or {})
        options=refs.get('options',[]); own=[o for o in options if o.get('source_row_id') in rows]
        if not own:continue
        approvals=[]
        for o in own:
            row=rows[o['source_row_id']]
            assert row['source_sha256']==SOURCE_HASH
            evidence=family_link(raw,d,row)
            # The verified S201M..S204M views use the exact body name; order
            # codes differ. A curve/current suffix does not change that body.
            exact=(d['type']=='MCB' and re.fullmatch(r'S20[1-4]M',d['product_code'])
                   and re.match(re.escape(d['product_code'])+r'-C\d+\b',row['item_name'])
                   and pole_compatible(d,row) and int(row['specifications']['In (A)'])<=63)
            assert evidence or exact,(d['product_code'],row['item_name'])
            approvals.append((o,row,evidence or {'source_model':d['product_code'],'basis':'exact_printed_model_and_poles','electrical_approval':False}))
        # Validate every linked view file before making the link visible.
        for v in raw.get('cad_don',[]):
            drawing=(path.parent/v['duong_dan']).resolve()
            assert drawing.is_relative_to(cat.resolve()) and drawing.is_file(),drawing
            preview=drawing.parent/'xem_truoc.svg'
            assert preview.is_file(),preview
            for f in (drawing,preview):files[f.relative_to(cat).as_posix()]=hashlib.sha256(f.read_bytes()).hexdigest()
        assert raw.get('cad_don')
        for option,row,evidence in approvals:
            option.update({'source_row_configuration_sha256':row_configuration_digest(row),
                'reviewed_device_model':d['product_code'],'reviewed_device_poles':device_poles(d),
                'geometry_compatibility_review':{**evidence,'scope':'Existing family CAD reference only; not exact ordering-code or electrical approval'},
                'exact_cad_match':False})
            result.append({'row_id':row['id'],'device_id':ident,'model':d['product_code'],'poles':device_poles(d)})
        refs['row_links_reviewed']=True
        d['catalog_references']=refs
        raw['catalog_tham_khao']=refs
        write(path,raw);changed.append(ident)
        overlay.setdefault('profiles',{}).setdefault(ident,{})['catalog_tham_khao']=refs
    assert [d for d in snapshot['items'] if d.get('brand')!='ABB']==other
    # The endpoint must return every reviewed association, including opaque
    # ABB ordering codes whose item_name is the CAD's printed body model.
    checks=[]
    for row_id in sorted({x['row_id'] for x in result}):
        row=rows[row_id]; linked=linked_cad_for_row(row,list(devices.values()))
        assert linked,(row_id,row['item_name'])
        checks.append({'row_id':row_id,'cad_devices':len(linked),'views':sum(len(d['views']) for d in linked)})
    write(snap_path,snapshot);write(overlay_path,overlay)
    legacy=cat/'_agent_index/browser_display_v5.json'
    if legacy.exists():
        old=read(legacy)
        for d in old['items']:
            if d['id'] in changed:d['catalog_references']=devices[d['id']]['catalog_references']
        write(legacy,old)
    report_path=ROOT/'app/data/abb_selected_pricebook_validation.json';report=read(report_path)
    report['cad']={'linked_price_rows':len(checks),'unlinked_price_rows':len(rows)-len(checks),
        'reviewed_profiles':len(changed),'verified_asset_files':len(files),'file_sha256':files,
        'associations':result,'detail_checks':checks,'complete_cad_coverage':False,
        'scope':'Existing family CAD only; no new manufacturer CAD or exact SKU approval asserted'}
    write(report_path,report)
    from scripts.enforce_abb_selected_source import main as enforce_selected_source
    enforce_selected_source()
    print(json.dumps({k:v for k,v in report['cad'].items() if k not in ('file_sha256','associations','detail_checks')}))


if __name__=='__main__':main()
