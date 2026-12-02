"""Link the four Mikro ZCT model faces checked against the selected pricebook."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.services.catalog_product_sections import device_poles
from app.services.ai.manufacturer_registry import canonical_brand
from app.services.price_row_cad_detail import linked_cad_for_row, row_configuration_digest
from app.services.catalogtb_browser import _snapshot_path
from app.services.library_catalog_information import source_rows
from scripts.import_himel_pricebook import read, write

MODELS = (
    ('ZCT 40S', 'TB-f73e5399c08c1961', 'A02_set5-V001'),
    ('ZCT 60S', 'TB-e503f05412ff07ad', 'REV20261118-3A983C'),
    ('ZCT 80S', 'TB-c2e3bb867ab98eac', 'A02_set6-V001'),
    ('ZCT 120S', 'TB-101a33d41154be2e', 'REV20261118-3A986E'),
)


def main():
    rows = {r['sku']: r for r in source_rows() if r['brand'] == 'Mikro'
            and r.get('source_url', '').endswith('/MIKRO-01-2026.pdf')}
    overlay_path = ROOT / 'app/data/catalogtb_published_information.json'
    overlay = read(overlay_path)
    snapshot = read(_snapshot_path())
    devices = {d['id']: d for d in snapshot['items']}
    for sku, cid, view_id in MODELS:
        device, row = devices[cid], rows[sku]
        assert canonical_brand(device['brand']) == 'Mikro' and device['product_code'].replace(' ', '').upper() == sku.replace(' ', '')
        assert view_id in {v['id'] for v in device['views']}
        refs = dict(device.get('catalog_references') or {})
        options = [o for o in refs.get('options', []) if o.get('basis') != 'mikro_dealer_2026_preview']
        options.append({
            'brand': 'Mikro', 'model': sku, 'source_row_id': row['id'], 'source_url': row['source_url'],
            'source_page': row['source_page'], 'specifications': row['specifications'],
            'cad_link_scope': 'reviewed_source_preview', 'basis': 'mikro_dealer_2026_preview',
            'reviewed_device_model': device['product_code'], 'reviewed_device_poles': device_poles(device),
            'source_row_configuration_sha256': row_configuration_digest(row), 'reviewed_view_ids': [view_id],
        })
        refs.update(options=options, category='CT', row_links_reviewed=True)
        device['catalog_references'] = refs
        overlay['profiles'].setdefault(cid, {})['catalog_tham_khao'] = refs
        linked = linked_cad_for_row(row, [device])
        assert len(linked) == 1 and linked[0]['reference_only'] and len(linked[0]['views']) == 1
    write(overlay_path, overlay)
    write(_snapshot_path(), snapshot)
    print('Linked 4 Mikro ZCT models to their reviewed source CAD faces.')


if __name__ == '__main__':
    main()
