"""ABB's user-selected PDF is the only published product-data authority."""
import copy
import json
from functools import lru_cache
from pathlib import Path

PATH=Path(__file__).resolve().parents[1]/'data/abb_selected_source_policy.json'


@lru_cache(maxsize=2)
def _read(stamp,size):
    return json.loads(PATH.read_text(encoding='utf8'))


def policy():
    if not PATH.is_file():return {}
    stat=PATH.stat();return _read(stat.st_mtime_ns,stat.st_size)


def is_scoped(device):
    return str(device.get('brand') or '').strip().upper()=='ABB' and bool(policy())


def allowed(device):
    if not is_scoped(device):return True
    return (device.get('id') or device.get('catalog_id')) in policy().get('profiles',{})


def sanitize(device):
    if not is_scoped(device):return device
    rule=policy().get('profiles',{}).get(device.get('id') or device.get('catalog_id'))
    if not rule:return {**device,'browser_hidden':True}
    out=copy.deepcopy(device)
    out['product_code']=rule['model'];out['spec']=copy.deepcopy(rule['specifications'])
    out['manufacturer_document']=policy()['source_url']
    out['auto_select']=False;out['needs_review']=True;out['reference_only']=True
    out['reference_note']='CAD tham khảo cùng model và số cực. Chưa xác nhận kích thước lắp đặt; không dùng để chèn tự động.'
    out['placement']='';out['spec_hint']=rule.get('poles') or ''
    out['search_aliases']=[rule['model']]
    for key in ('size','ordering_configurations','catalog_reference','reference_product_codes','recognition_review','visual_candidates','source_catalog_review'):
        out.pop(key,None)
    refs=copy.deepcopy(out.get('catalog_references') or {})
    refs['options']=[o for o in refs.get('options',[]) if o.get('brand')=='ABB'
        and o.get('source_row_id') in rule['row_ids'] and o.get('source_url')==policy()['source_url']]
    refs.update(source_row_scope='explicit_only',row_links_reviewed=True,selected_source_only=True,reference_only=True)
    out['catalog_references']=refs
    for view in out.get('views',[]):
        view['model_codes']=[rule['model']]
        view.pop('source_info',None);view.pop('spec',None)
    review=out.get('installation_review') or {}
    out['installation_review']={**review,'body_mount_verified':False,'auto_cutout_allowed':False,
        'automatic_standoff_allowed':False,'release_ready':False,'cutout':None}
    return out


def sanitize_catalog(data):
    if not policy():return data
    items=[sanitize(d) for d in data['items'] if allowed(d)]
    return {**data,'items':items,'total':len(items),'view_count':sum(len(d.get('views',[])) for d in items),
        'categories':[{**c,'count':sum(d['category']==c['name'] for d in items)} for c in data.get('categories',[])
            if any(d['category']==c['name'] for d in items)]}
