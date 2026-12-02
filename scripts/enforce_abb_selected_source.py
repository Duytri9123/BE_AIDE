"""Remove ABB enrichment outside the selected PDF; retain compatible CAD as references.

Original removed records and profiles are archived before publication changes.
No CAD geometry is resized without dimensions in the selected document.
"""
import copy
import hashlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.refresh_abb_selected_pricebook import read,write,SOURCE_HASH
from app.services.catalog_product_sections import device_poles,pole_compatible

URL='https://library.e.abb.com/public/8fa0d161aec14871ae110caa57108c49/9AKK108472A7059_vi_B_EL%20Vietnam%20Master%20price%20list%202026%20%28VIE%29.pdf'


def main():
    cat=ROOT/'data/CatalogTB';data_root=ROOT/'app/data'
    backup=ROOT/'storage/catalog-pricebooks/backups/abb-selected-source-20261128'
    backup.mkdir(parents=True,exist_ok=True)
    def archive(key,value):
        path=backup/(key+'.json')
        if not path.exists():write(path,value)
    rows={r['id']:r for r in read(data_root/'supplier_pricebooks.json')['items'] if r['brand']=='ABB'}
    report_path=data_root/'abb_selected_pricebook_validation.json';report=read(report_path)
    assert len(rows)==report['verified_price_rows'] and all(r.get('source_sha256')==SOURCE_HASH and r['source_url']==URL for r in rows.values())
    archive('previous_validation',report)
    associations=report['cad']['associations'];approved={}
    for a in associations:
        assert a['row_id'] in rows
        approved.setdefault(a['device_id'],set()).add(a['row_id'])
    snapshot_path=cat/'_agent_index/browser_display_v6.json';snapshot=read(snapshot_path)
    archive('previous_browser_abb',[d for d in snapshot['items'] if d.get('brand')=='ABB'])
    devices={d['id']:d for d in snapshot['items'] if d.get('brand')=='ABB'}
    assert set(approved)<=set(devices)
    profiles={};rules={};hidden=[];raw_updates=[]
    overlay_path=data_root/'catalogtb_published_information.json';overlay=read(overlay_path)
    archive('previous_overlay_abb',{k:v for k,v in overlay['profiles'].items() if k in devices})
    for path in (cat/'ABB/ThietBi').rglob('thong_tin_thiet_bi.json'):
        rel=path.relative_to(cat).as_posix();ident='TB-'+hashlib.sha1(rel.encode()).hexdigest()[:16]
        raw=read(path);archive('profile-'+ident,raw)
        for view in raw.get('cad_don',[]):
            view['bo_tri_trong_tu']={**(view.get('bo_tri_trong_tu') or {}),'cho_phep_chen':False}
        raw.update(auto_select=False,needs_review=True)
        if ident not in approved:
            raw['browser_hidden']=True;hidden.append(ident)
            raw['catalog_tham_khao']={'options':[],'source_row_scope':'explicit_only','selected_source_only':True}
            overlay['profiles'].pop(ident,None);overlay['profiles'].pop(rel,None)
            raw_updates.append((path,raw));continue
        d=devices[ident];selected=[rows[k] for k in sorted(approved[ident])]
        assert all(pole_compatible(d,r) for r in selected)
        poles=device_poles(d)
        # Only identical values printed for every linked configuration may be
        # shared at the family level. Row-specific ratings stay on price rows.
        common={k:v for k,v in selected[0]['specifications'].items()
            if k not in {'Mã đặt hàng','Mô tả','Tên hàng','Họ thiết bị','Số cực'}
            and all(r['specifications'].get(k)==v for r in selected)}
        if poles:common['so_cuc']=poles
        rule={'model':d['product_code'],'poles':poles,'specifications':common,'row_ids':[r['id'] for r in selected]}
        rules[ident]=rule
        originals={o.get('source_row_id'):o for o in (d.get('catalog_references') or {}).get('options',[])}
        opts=[]
        from app.services.price_row_cad_detail import row_configuration_digest
        for r in selected:
            o=originals[r['id']]
            opts.append({'brand':'ABB','model':r['sku'],'source_row_id':r['id'],
                'specifications':copy.deepcopy(r['specifications']),'source_url':URL,'source_page':r['source_page'],
                'basis':'selected_pdf_model_and_poles','exact_cad_match':False,
                'source_row_configuration_sha256':row_configuration_digest(r),'reviewed_device_model':d['product_code'],
                'reviewed_device_poles':poles,'geometry_compatibility_review':{
                    'source_model':d['product_code'],'electrical_approval':False,
                    'dimensions_verified_by_selected_pdf':False},'cad_link_scope':'selected_source_family_reference'})
        refs={'category':d['type'],'options':opts,'source_row_scope':'explicit_only',
            'row_links_reviewed':True,'selected_source_only':True,'reference_only':True,'source_sha256':SOURCE_HASH}
        # Replace prior enrichment instead of leaving old installation and
        # seller facts beside the PDF-only contract.
        keep=('nhom','ten_kieu','ten_san_pham','hang_xac_nhan','ma_dong_san_pham','ban_chat',
              'cad_don','cac_hinh_cad','cad_chen_tu')
        raw={k:v for k,v in raw.items() if k in keep}
        raw.update(thong_so=common,catalog_tham_khao=refs,auto_select=False,needs_review=True,browser_hidden=False,
            tai_lieu_hang=URL,nguon_tham_khao=[URL],tu_khoa_tim_kiem=[d['product_code']],
            nhan_dien_ai={'loai_thiet_bi_code':d['type'],'exact_SKU_confirmed':False},
            source_catalog_review={'source_url':URL,'source_sha256':SOURCE_HASH,
                'scope':'Product identity and price from selected PDF; existing drawing is a family reference only',
                'dimensions_verified':False,'automatic_insertion_allowed':False})
        raw_updates.append((path,raw));profiles[ident]=refs
        overlay['profiles'][ident]={'catalog_tham_khao':refs}
    assert set(rules)==set(approved)
    removed={}
    for name in ('web_catalog_offers.json','external_product_information.json','manufacturer_pricebook_completion.json'):
        path=data_root/name
        if not path.exists():continue
        payload=read(path);old=payload.get('items',[]);excluded=[r for r in old if r.get('brand')=='ABB']
        if excluded:
            archive(name.removesuffix('.json'),excluded)
            others=[r for r in old if r.get('brand')!='ABB'];payload['items']=others
            if isinstance(payload.get('manufacturers'),dict):payload['manufacturers'].pop('ABB',None)
            write(path,payload)
            assert [r for r in read(path)['items'] if r.get('brand')!='ABB']==others
        archived=backup/(name.removesuffix('.json')+'.json')
        removed[name]=len(read(archived)) if archived.exists() else 0
    doc_path=data_root/'catalog_documents.json';docs=read(doc_path)
    archive('catalog_documents_abb',[d for d in docs['items'] if d.get('brand')=='ABB'])
    docs['items']=[d for d in docs['items'] if d.get('brand')!='ABB']+[{
        'brand':'ABB','title':'ABB Việt Nam · Danh mục sản phẩm thông dụng và bảng giá 2026',
        'url':URL,'source_label':'ABB Việt Nam 2026','download_urls':['/device-catalog/documents/abb-2026'],
        'status':'reviewed_selected_source','edition':'2026','effective_date':None,'vat_status':'excluded',
        'source_sha256':SOURCE_HASH,'checked_at':report['checked_at']}]
    write(doc_path,docs)
    policy={'schema_version':1,'mode':'selected_pdf_only','source_url':URL,'source_sha256':SOURCE_HASH,
        'profiles':rules,'cad_scope':'reference_only','automatic_insertion_allowed':False}
    write(data_root/'abb_selected_source_policy.json',policy)
    for path,raw in raw_updates:write(path,raw)
    write(overlay_path,overlay)
    from app.services.abb_selected_source import sanitize
    for name in ('browser_display_v5.json','browser_display_v6.json'):
        path=cat/'_agent_index'/name
        if not path.exists():continue
        snap=read(path);others=copy.deepcopy([d for d in snap['items'] if d.get('brand')!='ABB'])
        for d in snap['items']:
            if d.get('brand')=='ABB' and d['id'] in profiles:d['catalog_references']=profiles[d['id']]
        snap['items']=[sanitize(d) for d in snap['items'] if d.get('brand')!='ABB' or d['id'] in profiles]
        snap['total']=len(snap['items']);snap['view_count']=sum(len(d['views']) for d in snap['items'])
        snap['categories']=[{**c,'count':sum(d['category']==c['name'] for d in snap['items'])} for c in snap['categories']]
        snap['categories']=[c for c in snap['categories'] if c['count']]
        assert [d for d in snap['items'] if d.get('brand')!='ABB']==others
        write(path,snap)
    with sqlite3.connect(cat/'_agent_index/equipment_catalog.sqlite') as db:
        abb=[json.loads(r[0]) for r in db.execute("SELECT record_json FROM equipment WHERE brand='ABB'")]
        archive('equipment_database_abb',abb)
        for rec in abb:
            ident=rec['catalog_id']
            if ident not in rules:
                db.execute('DELETE FROM equipment WHERE catalog_id=?',(ident,));db.execute('DELETE FROM equipment_fts WHERE catalog_id=?',(ident,));continue
            rule=rules[ident];rec['specifications']=copy.deepcopy(rule['specifications'])
            rec.update(price=None,auto_select=False,reference_only=True)
            rec['cad']['status']='family_reference_dimensions_unverified'
            rec['evidence']={'source_url':URL,'source_sha256':SOURCE_HASH,'exact_cad_match':False,'dimensions_verified':False}
            db.execute('UPDATE equipment SET record_json=?,price_vnd=NULL,cad_status=? WHERE catalog_id=?',
                (json.dumps(rec,ensure_ascii=False),rec['cad']['status'],ident))
        current=[json.loads(r[0]) for r in db.execute('SELECT record_json FROM equipment')]
    export=cat/'_agent_index/equipment_catalog.jsonl'
    pending=export.with_suffix('.tmp');pending.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in current),encoding='utf8');pending.replace(export)
    manifest_path=cat/'_agent_index/manifest.json'
    if manifest_path.exists():
        manifest=read(manifest_path);manifest.update(records=len(current),catalogtb_profiles=len(current));write(manifest_path,manifest)
    frontend=ROOT.parent/'AIDE/packages/cad-viewer-example'
    for folder in (ROOT/'storage/catalog-images/abb',frontend/'public/catalog-images/abb',frontend/'dist/catalog-images/abb'):
        for stem in ('mccb_xt','mcb_sh200','contactor_ax','relay_ta'):
            path=folder/(stem+'.svg')
            if path.is_file():
                saved=backup/'obsolete-images'/path.relative_to(ROOT.parent)
                saved.parent.mkdir(parents=True,exist_ok=True)
                if not saved.exists():shutil.copy2(path,saved)
                path.unlink()
    report['selected_source_cleanup']={'mode':'selected_pdf_only','removed_rows':removed,
        'hidden_incompatible_cad_profiles':hidden,'retained_reference_profiles':len(profiles),
        'retained_reference_price_rows':len({a['row_id'] for a in associations}),
        'removed_library_records':len([r for r in read(backup/'equipment_database_abb.json') if r['catalog_id'] not in rules]),
        'automatic_insertion_allowed':False,'other_manufacturers_preserved':True,
        'backup':str(backup.relative_to(ROOT))}
    report['cad']['scope']='Selected-PDF product identities only; compatible existing CAD retained as references; dimensions and automatic insertion not approved'
    write(report_path,report)
    print(json.dumps(report['selected_source_cleanup'],ensure_ascii=False))


if __name__=='__main__':main()
