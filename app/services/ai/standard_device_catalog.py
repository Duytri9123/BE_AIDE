"""Dynamic catalog lookup for takeoff devices backed by published pricebooks (no hardcoded SKUs or prices)."""
from collections import defaultdict
from typing import Any, Dict, List


_CATEGORY_ALIASES = {
    'PILOT_LIGHT': 'LIGHT',
    'LAMP': 'LIGHT',
    'PUSH_BUTTON': 'PUSHBUTTON',
    'BUTTON': 'PUSHBUTTON',
    'SELECTOR_SWITCH': 'SELECTOR',
    'SELECTOR_SWITCH_3_POSITION': 'SELECTOR',
    'OVERLOAD_PROTECTION': 'THERMAL_RELAY',
    'INTERMEDIATE_RELAY': 'RELAY',
    'CURRENT_TRANSFORMER': 'CT',
    'EFR': 'EARTH_LEAKAGE_RELAY',
    'ELR': 'EARTH_LEAKAGE_RELAY',
}


def get_standard_candidates(
    category: str,
    spec: str = "",
    name: str = "",
    poles: int = None,
    in_a: float = None,
    icu_ka: float = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Query published supplier pricebooks grouped by brand without inventing SKUs, ratings, or prices."""
    cat = str(category or "").upper().strip()
    if not cat:
        return {}
    norm_cat = _CATEGORY_ALIASES.get(cat, cat)

    try:
        from app.services.ai.manufacturer_registry import canonical_brand
        from app.services.ai.takeoff_pricebook import match_device, published_rows
        rows = published_rows()
    except Exception:
        return {}
    if not rows:
        return {}

    by_brand: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        raw_b = str(r.get('brand') or '').strip()
        if raw_b:
            by_brand[canonical_brand(raw_b) or raw_b].append(r)

    candidates: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for brand in sorted(by_brand.keys()):
        brand_rows = by_brand[brand]
        probe = {
            'category': norm_cat,
            'spec': spec or '',
            'name': name or '',
            'brand': brand,
            'poles': poles,
            'in_a': in_a,
            'icu_ka': icu_ka,
        }
        try:
            res = match_device(probe, brand_rows, candidate_limit=3)
        except Exception:
            continue
        choices = res.get('choices') or []
        if not choices:
            continue
        is_matched = res.get('status') == 'matched'
        for c in choices[:2]:
            sku = c.get('sku') or ''
            if not sku:
                continue
            candidates[brand].append({
                'price_row_id': c.get('price_row_id'),
                'catalog_id': c.get('catalog_id'),
                'sku': sku,
                'name': c.get('name') or sku,
                'brand': c.get('brand') or brand,
                'price': c.get('price'),
                'specifications': c.get('specifications') or {},
                'source': 'published_pricebook',
                'rating_complete': bool(is_matched),
                'auto_selectable': bool(c.get('auto_selectable') and is_matched),
                'reason': c.get('reason') or f"Đối chiếu từ bảng giá đã công bố ({brand}).",
            })

    return dict(candidates)


def enrich_device_with_standard_candidates(device: Any) -> None:
    """Enrich a device candidate with published catalog suggestions when catalog_candidates is empty."""
    existing = getattr(device, 'catalog_candidates', None) or {}
    if existing and any(len(rows) > 0 for rows in existing.values()):
        return

    cat = getattr(device, 'category', '') or ''
    spec = getattr(device, 'spec', '') or ''
    name = getattr(device, 'name', '') or ''
    poles = getattr(device, 'poles', None)
    in_a = getattr(device, 'in_a', None)
    icu_ka = getattr(device, 'icu_ka', None)

    standard = get_standard_candidates(cat, spec, name, poles, in_a, icu_ka)
    if standard:
        merged = dict(existing)
        for brand, rows in standard.items():
            merged.setdefault(brand, []).extend(rows)
        device.catalog_candidates = merged
