"""Only identified equipment belongs in the customer procurement library."""
import re
from .ai.manufacturer_registry import canonical_brand

UNRESOLVED=re.compile(r'chưa\s*(?:rõ|xác\s*định)|unknown|unidentified|^\*|^(?:SRC_|SOURCE_|cluster)',re.I)

def public_device_allowed(device):
 if device.get('browser_hidden'):return False
 if device.get('brand_kind')=='generic':return True
 maker=canonical_brand(device.get('brand'))
 from .abb_selected_source import allowed
 if not allowed(device):return False
 model=str(device.get('product_code') or '').strip()
 if not maker or maker.casefold() in {'asian','asia','unknown','chưa xác định'}:return False
 if not model or UNRESOLVED.search(model):return False
 if UNRESOLVED.search(str(device.get('display') or '')):return False
 return True

def normalized_brand_labels(values):
 return sorted({canonical_brand(v) for v in values if canonical_brand(v)})

def public_profile_allowed(profile,path,root):
 from .library_manufacturer_identity import identity_for_profile
 from .catalog_source_identification import apply_source_identification
 identity=identity_for_profile(profile,path,root)
 reviewed=identity.get('reviewed_description') or {}
 candidate={**identity,'browser_hidden':profile.get('browser_hidden'),
  'product_code':reviewed.get('product_code') or profile.get('ma_dong_san_pham'),
  'display':reviewed.get('display') or profile.get('ten_san_pham') or profile.get('ten_kieu')}
 import hashlib
 candidate['id']='TB-'+hashlib.sha1(path.relative_to(root).as_posix().encode()).hexdigest()[:16]
 # Use the same hash-bound source-label review as the browser. A missing raw
 # model field does not invalidate a label already read and verified in CAD.
 apply_source_identification(candidate,profile,path,root)
 return public_device_allowed(candidate)

def selected_model_rows(device,rows,model):
    if not model:
        return rows
    from .catalog_view_models import view_models
    from .catalog_price_geometry_links import model_key
    models = {m for view in device.get('views', []) for m in view_models(device, view)}
    if model not in models:
        raise ValueError('Mã thiết bị không thuộc bộ CAD đã chọn.')

    def label(value):
        return re.sub('[‐‑‒–—−－]', '-', str(value or '').strip()).casefold()

    # Prefer the full CAD label when one model extends another (JD-5 / JD-5-80B).
    names = sorted({label(m) for m in models}, key=len, reverse=True)
    pattern = re.compile('(?:' + '|'.join(map(re.escape, names)) + r')(?=$|[\s/,(\-])')
    selected = label(model)
    brand = canonical_brand(device.get('brand'))
    family_key = model_key(model)

    def matches(row):
        specs = row.get('specifications') or {}
        codes = [label(row.get(k)) for k in ('sku', 'item_name', 'name')]
        named = {m[0] for code in codes if (m := pattern.match(code))}
        if named:
            return selected in named
        # Pricebooks may print TA25DU for TA25-DU or AX09 for AX9.
        if family_key and any(model_key(specs.get(k)) == family_key for k in ('Họ thiết bị', 'Mã thân')):
            return True
        if brand == 'LS Electric' and str(device.get('type')).upper() == 'CONTACTOR' and re.fullmatch(r'mc-\d+', selected):
            return any(re.match(re.escape(selected) + r'[ab](?=$|[\s/(])', code) for code in codes)
        if brand == 'Schneider Electric' and selected == 'ic60':
            return label(specs.get('Họ thiết bị')) in {'ic60a', 'ic60n', 'ic60h', 'ic60l'}
        return False

    return [row for row in rows if matches(row)]
