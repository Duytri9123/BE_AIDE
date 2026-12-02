"""Publish the three individually isolated native reference views of Himel HBSM."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys

import ezdxf
from ezdxf import bbox
from ezdxf.addons import Importer
from ezdxf.addons.drawing import Frontend, RenderContext, layout, svg
from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration, HatchPolicy
from ezdxf.disassemble import recursive_decompose

ROOT = Path(__file__).resolve().parents[1]
CAT = ROOT / 'data/CatalogTB'
sys.path.insert(0, str(ROOT))
from scripts.import_himel_pricebook import read, write
from app.services.price_row_cad_detail import row_configuration_digest

# The ninth drawing is headed 60 kVAr but its label says 50 kVAr.
VIEWS = (
    ('D313', 'HBSM00450000503D'), ('D481', 'HBSM00450001003D'),
    ('D5F9', 'HBSM00450001503D'), ('D77E', 'HBSM00450002003D'),
    ('D903', 'HBSM00450002503D'), ('DB9D', 'HBSM00450003003D'),
    ('DCEE', 'HBSM00450004003M'), ('DE6B', 'HBSM00450005003M'),
)
FACES = ('Mặt trước', 'Mặt bên', 'Mặt trên')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extent(entities):
    box = bbox.extents(entities)
    return [box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y]


def divided(ranges):
    merged = []
    for low, high in sorted(ranges):
        if not merged or low > merged[-1][1] + 1:
            merged.append([low, high])
        else:
            merged[-1][1] = max(merged[-1][1], high)
    return merged


def projections(doc, handle):
    insert = doc.entitydb[handle]
    items = []
    for entity in recursive_decompose([insert]):
        if entity.dxf.get('invisible', 0) or entity.dxftype() in {'TEXT', 'MTEXT', 'DIMENSION', 'ATTRIB'}:
            continue
        box = bbox.extents([entity])
        if box.has_data:
            items.append((entity, [box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y]))
    x_ranges = divided((b[0], b[2]) for _, b in items)
    if len(x_ranges) != 2:
        raise ValueError(f'Expected clean left and right projection groups in {handle}')
    left = [(e, b) for e, b in items if b[2] <= x_ranges[0][1]]
    right = [e for e, b in items if b[0] >= x_ranges[1][0]]
    y_ranges = divided((b[1], b[3]) for _, b in left)
    if len(y_ranges) != 2:
        raise ValueError(f'Expected two isolated projections in the left group of {handle}')
    top = [e for e, b in left if b[3] <= y_ranges[0][1]]
    front = [e for e, b in left if b[1] >= y_ranges[1][0]]
    if sum(map(len, (front, right, top))) != len(items):
        raise ValueError(f'Unassigned entities in {handle}')
    return front, right, top


def save_view(doc, entities, target):
    out = ezdxf.new('R2018')
    # Header units in the source are inconsistent with the drawing annotations.
    # Keep source coordinates, expose the views as reference only.
    out.units = 0
    importer = Importer(doc, out)
    importer.import_entities(entities)
    importer.finalize()
    msp = out.modelspace()
    if len(msp) != len(entities):
        raise ValueError('CAD import dropped a source entity')
    x0, y0, x1, y1 = extent(msp)
    for entity in msp:
        entity.translate(-x0, -y0, 0)
    if out.audit().errors or x1 <= x0 or y1 <= y0:
        raise ValueError('Invalid projected geometry')
    target.mkdir(parents=True, exist_ok=True)
    out.saveas(target / 'ban_ve.dxf')
    backend = svg.SVGBackend()
    preview_config = Configuration(
        hatch_policy=HatchPolicy.SHOW_OUTLINE, background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK,
    )
    Frontend(RenderContext(out), backend, config=preview_config).draw_layout(msp)
    (target / 'xem_truoc.svg').write_text(backend.get_string(layout.Page(160, 120, layout.Units.mm)), 'utf8')
    return {'bounds_source': [x0, y0, x1, y1], 'entities': len(msp),
            'dxf_sha256': digest(target / 'ban_ve.dxf'), 'preview_sha256': digest(target / 'xem_truoc.svg')}


def reference_record(profile, folder, brand, category, sku):
    asset_path = folder.relative_to(CAT).as_posix()
    cid = 'TB-' + hashlib.sha1((asset_path + '/thong_tin_thiet_bi.json').encode()).hexdigest()[:16]
    views = []
    for entry in profile['cad_don']:
        path = 'catalogtb/' + asset_path + '/' + entry['duong_dan']
        views.append({'id': entry['id_hinh_goc'], 'face': entry['huong_nhin'],
                      'dxf': {'path': path, 'exists': True},
                      'preview': {'path': path.replace('ban_ve.dxf', 'xem_truoc.svg'), 'exists': True}})
    return {'catalog_id': cid, 'record_type': 'source_cad_device_or_assembly', 'display_name': profile['ten_san_pham'],
            'brand': brand, 'brand_verified': True, 'category': category, 'model': sku,
            'specifications': {}, 'auto_select': False, 'cad': {'status': 'source_cad_reference',
            'default_view_id': views[0]['id'], 'views': views, 'dxf': views[0]['dxf'],
            'preview': views[0]['preview']}}


def publish_reference_records(records, aliases):
    idx = CAT / '_agent_index'
    with sqlite3.connect(idx / 'equipment_catalog.sqlite') as db:
        for r in records:
            cid = r['catalog_id']
            fields = (cid, r['brand'], r['category'], r['model'], r['display_name'])
            db.execute('INSERT OR REPLACE INTO equipment VALUES (?,?,?,?,?,?,?,?,?)',
                       (*fields, r['record_type'], None, r['cad']['status'], json.dumps(r, ensure_ascii=False)))
            db.execute('DELETE FROM equipment_fts WHERE catalog_id=?', (cid,))
            db.execute('INSERT INTO equipment_fts VALUES (?,?,?,?,?,?)', (*fields, aliases))
    from scripts.supplement_chint_native2d import sync_agent_export
    sync_agent_export([r['catalog_id'] for r in records])
    from app.services.catalogtb_browser import _build_browser_data, _snapshot_path
    snapshot = _build_browser_data()
    assert {r['catalog_id'] for r in records} <= {r['id'] for r in snapshot['items']}
    write(_snapshot_path(), snapshot)


def main(work, apply):
    source = work / 'source.dwg'
    sha = digest(source)
    if not sha.startswith('3a9d2405ca066dab'):
        raise ValueError('The reviewed source DWG changed')
    doc = ezdxf.readfile(work / 'source.dxf')
    rows = {r['sku']: r for r in read(ROOT / 'app/data/supplier_pricebooks.json')['items']
            if r['brand'] == 'Himel' and r['category'] == 'CAPACITOR'}
    records = []
    source_target = CAT / 'NguonCapNhat' / f'20261128_{sha[:12]}' / 'source.dwg'
    for handle, sku in VIEWS:
        device_views = projections(doc, handle)
        folder = CAT / 'Himel/ThietBi' / sku
        target_root = folder if apply else work / 'review' / sku
        profile = {'hang_xac_nhan': 'Himel', 'nhom': 'Tụ bù', 'ten_san_pham': f'Tụ bù Himel {sku}',
                   'ma_dong_san_pham': sku, 'thong_so': {}, 'auto_select': False, 'needs_review': True,
                   'tu_khoa_tim_kiem': [sku, 'HBSM', 'Himel'],
                   'nhan_dien_ai': {'loai_thiet_bi_code': 'CAPACITOR', 'fabrication_ready': False},
                   'cad_don': [], 'source_catalog_review': {'source_file': source_target.relative_to(CAT).as_posix(),
                   'source_sha256': sha, 'source_handle': handle, 'source_insunits': doc.units,
                   'geometry_unit_status': 'unconfirmed', 'source_label': sku}}
        row = rows[sku]
        profile['catalog_tham_khao'] = {'category': 'CAPACITOR', 'row_links_reviewed': True, 'options': [{
            'brand': 'Himel', 'model': sku, 'source_row_id': row['id'],
            'specifications': row['specifications'], 'source_page': row['source_page'],
            'source_url': row['source_url'], 'cad_link_scope': 'reviewed_source_preview',
            'reviewed_device_model': sku, 'reviewed_device_poles': None,
            'source_row_configuration_sha256': row_configuration_digest(row)}]}
        for face, entities in zip(FACES, device_views, strict=True):
            view_id = f'HIMEL-HBSM-{handle}-{FACES.index(face)+1}'
            relative = f'CadDon/{view_id}/ban_ve.dxf'
            target = target_root / Path(relative).parent
            evidence = save_view(doc, entities, target)
            entry = {'id_hinh_goc': view_id, 'huong_nhin': face, 'duong_dan': relative,
                     'asset_role': 'source_reference', 'bo_tri_trong_tu': {'cho_phep_chen': False},
                     'source_revision': evidence}
            profile['cad_don'].append(entry)
        write(target_root / 'thong_tin_thiet_bi.json', profile)
        if apply:
            records.append(reference_record(profile, folder, 'Himel', 'CAPACITOR', sku))
    if apply:
        source_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, source_target)
        publish_reference_records(records, 'HBSM')
    print(json.dumps({'profiles': len(VIEWS), 'views': len(VIEWS)*3, 'applied': apply,
                      'pending': 'DFE7 · conflicting 50/60 kVAr source labels'}))


if __name__ == '__main__':
    main(Path(sys.argv[1]), '--apply' in sys.argv[2:])
