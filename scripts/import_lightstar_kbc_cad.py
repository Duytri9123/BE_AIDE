"""Extract the reviewed LightStar KBC projections and link each exact price model."""
from pathlib import Path
import re
import shutil
import sys

import ezdxf
from ezdxf import bbox
from ezdxf.disassemble import recursive_decompose

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.import_himel_hbsm_cad import (
    CAT, ROOT, digest, publish_reference_records, read, reference_record, save_view, write,
)
from app.services.price_row_cad_detail import row_configuration_digest

MODELS = {
    'KBC-03S': ('f4b47ad4394ec601', (
        ('Mặt trước', (19, 645, 157, 776)), ('Mặt bên', (178, 645, 266, 776)),
        ('Mặt sau', (282, 645, 415, 776)),
    )),
    'KBC-05S': ('da3d26156321a286', (
        ('Mặt trước', (-1069, -857, -885, -709)), ('Mặt bên', (-884, -857, -788, -708)),
        ('Hình chiếu ngang', (-1065, -704, -867, -611)),
    )),
    'KBC-06S': ('e1f4cf291207ee25', (
        ('Mặt trước', (-290, 193, -127, 351)), ('Mặt bên', (-116, 193, -36, 361)),
        ('Hình chiếu ngang', (-280, 84, -129, 179)),
    )),
    'KBC-12S': ('3c9654d051fe572c', (
        ('Mặt trước', (-726, -866, -507, -708)), ('Mặt bên', (-506.7, -866, -427, -706)),
        ('Hình chiếu ngang', (-725, -704, -498, -612)),
    )),
}
GEOMETRY = {'ARC', 'LINE', 'LWPOLYLINE', 'CIRCLE', 'ELLIPSE', 'SPLINE', 'POLYLINE', 'HATCH'}


def main(work, apply):
    rows = {r['sku']: r for r in read(ROOT / 'app/data/supplier_pricebooks.json')['items'] if r['brand'] == 'LightStar'}
    records = []
    for sku, (prefix, projections) in MODELS.items():
        source = work / prefix / 'source.dwg'
        if not digest(source).startswith(prefix):
            raise ValueError(f'Source drawing changed for {sku}')
        doc = ezdxf.readfile(source.with_suffix('.dxf'))
        inventory = read(source.with_name('inventory.json'))
        labels = {re.sub(r'[^A-Z0-9]', '', label.upper()) for _, label, _ in inventory['labels']}
        if re.sub(r'[^A-Z0-9]', '', sku) not in labels:
            raise ValueError(f'Model title absent in {sku}')
        geometry = []
        for entity in recursive_decompose(e for e in doc.modelspace() if e.dxftype() in GEOMETRY or e.dxftype() == 'INSERT'):
            if entity.dxftype() not in GEOMETRY or entity.dxf.get('invisible', 0):
                continue
            ext = bbox.extents([entity])
            if ext.has_data:
                geometry.append((entity, ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y))
        row = rows[sku]
        folder = CAT / 'BienDong/LightStar/BienDongBaPha' / sku
        target = folder if apply else work / 'lightstar-review' / sku
        source_target = CAT / 'NguonCapNhat' / f'20261128_{prefix[:12]}' / 'source.dwg'
        profile = {
            'hang_xac_nhan': 'LightStar', 'nhom': 'Biến dòng',
            'ten_san_pham': f'Biến dòng LightStar {sku}', 'ma_dong_san_pham': sku, 'thong_so': {},
            'auto_select': False, 'needs_review': True, 'tu_khoa_tim_kiem': ['LightStar', sku, 'CT'],
            'nhan_dien_ai': {'loai_thiet_bi_code': 'CT', 'fabrication_ready': False}, 'cad_don': [],
            'source_catalog_review': {
                'source_file': source_target.relative_to(CAT).as_posix(), 'source_sha256': digest(source),
                'source_insunits': doc.units, 'geometry_unit_status': 'unconfirmed', 'source_label': sku,
            },
            'catalog_tham_khao': {'category': 'CT', 'row_links_reviewed': True, 'options': [{
                'brand': 'LightStar', 'model': sku, 'source_row_id': row['id'],
                'specifications': row['specifications'], 'source_page': row['source_page'],
                'source_url': row['source_url'], 'cad_link_scope': 'reviewed_source_preview',
                'reviewed_device_model': sku, 'reviewed_device_poles': None,
                'source_row_configuration_sha256': row_configuration_digest(row),
            }]},
        }
        for index, (face, (x0, y0, x1, y1)) in enumerate(projections, 1):
            selected = [entity for entity, left, bottom, right, top in geometry
                        if x0 <= left <= right <= x1 and y0 <= bottom <= top <= y1]
            if len(selected) < 30:
                raise ValueError(f'Unexpectedly sparse geometry in {sku} {face}')
            view_id = f'LIGHTSTAR-{sku}-{index}'
            relative = f'CadDon/{view_id}/ban_ve.dxf'
            evidence = save_view(doc, selected, target / Path(relative).parent)
            profile['cad_don'].append({'id_hinh_goc': view_id, 'huong_nhin': face, 'duong_dan': relative,
                                       'asset_role': 'source_reference', 'bo_tri_trong_tu': {'cho_phep_chen': False},
                                       'source_revision': evidence})
        write(target / 'thong_tin_thiet_bi.json', profile)
        if apply:
            source_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, source_target)
            records.append(reference_record(profile, folder, 'LightStar', 'CT', sku))
        print(sku, [(entry['huong_nhin'], entry['source_revision']['entities']) for entry in profile['cad_don']],
              flush=True)
    if apply:
        publish_reference_records(records, 'LightStar KBC current transformer biến dòng')


if __name__ == '__main__':
    main(Path(sys.argv[1]), '--apply' in sys.argv[2:])
