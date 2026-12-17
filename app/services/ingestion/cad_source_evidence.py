"""Exact CAD labels and relative viewports. Coordinates are navigation, not dimensions."""
import hashlib
import re
import unicodedata
from copy import deepcopy
from functools import lru_cache
from pathlib import Path


def plain(value):
    return ''.join(c for c in unicodedata.normalize('NFD', str(value).upper().replace('Đ', 'D')) if not unicodedata.combining(c))


def validate_region(region):
    import math
    if region is None:
        return None
    if (not isinstance(region, (list, tuple)) or len(region) != 4
            or any(type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 1 for v in region)
            or region[0] >= region[2] or region[1] >= region[3]):
        raise ValueError('source_region phải là [trái,trên,phải,dưới] trong 0..1.')
    return list(region)


def region_world(bounds, region=None):
    left, bottom, right, top = bounds
    if region is None:
        return list(bounds)
    x1, y1, x2, y2 = validate_region(region)
    return [left + x1*(right-left), top-y2*(top-bottom), left+x2*(right-left), top-y1*(top-bottom)]


def region_normalized(bounds, window):
    left, bottom, right, top = bounds
    x1, y1, x2, y2 = window
    return [float(max(0.0, (x1-left)/(right-left))), float(max(0.0, (top-y2)/(top-bottom))),
            float(min(1.0, (x2-left)/(right-left))), float(min(1.0, (top-y1)/(top-bottom)))]


@lru_cache(maxsize=8)
def _metadata(path, mtime, size):
    import ezdxf
    from ezdxf import bbox
    from app.services.ingestion.cad_parser import CadParserService
    doc = ezdxf.readfile(path)
    labels = CadParserService.extract_text_labels(doc)
    for n, row in enumerate(labels):
        row['text'] = CadParserService._sanitize_text(row['text'])
        row['id'] = 'cad_label_' + str(n)
    # An overview must cover every panel. Bare labels such as "MCB" are
    # frequently separated from their ratings, and cannot define a safe crop.
    if labels:
        focus = labels
        h = max(r['height'] for r in focus)
        left = min(
            min(r['x'], (r.get('bounds') or [r['x'], r['y'], r['x'], r['y']])[0])
            for r in focus
        )
        right = max(
            max(
                (r.get('bounds') or [r['x'], r['y'], r['x'], r['y']])[2],
                r['x'] + min(len(r['text']), 120) * r['height'] * 0.85,
            )
            for r in focus
        )
        bottom = min(
            min(r['y'], (r.get('bounds') or [r['x'], r['y'], r['x'], r['y']])[1])
            for r in focus
        ) - h * 5
        top = max(
            max(r['y'], (r.get('bounds') or [r['x'], r['y'], r['x'], r['y']])[3])
            for r in focus
        ) + h * 3
    else:
        extent = bbox.extents(doc.modelspace(), fast=True)
        if not extent.has_data:
            return {'bounds': None, 'labels': labels, 'rows': [], 'panels': []}
        left, bottom, right, top = extent.extmin.x, extent.extmin.y, extent.extmax.x, extent.extmax.y
    pad_x = max(right - left, 1) * 0.03
    pad_y = max(top - bottom, 1) * 0.02
    bounds = [left - pad_x, bottom - pad_y, right + pad_x, top + pad_y]
    titles = [r for r in labels if 'SO DO NGUYEN LY' in plain(r['text']) or 'SINGLE LINE' in plain(r['text'])]
    panels = []
    for t in titles:
        same_column = [q for q in titles if q['y'] < t['y'] and abs(q['x']-t['x']) < max(t['height'],q['height'])*20]
        lower = max((q['y']+q['height']*1.5 for q in same_column), default=bounds[1])
        window = [bounds[0], lower, bounds[2], min(bounds[3],t['y']+t['height']*3)]
        panels.append({'title': t['text'], 'region': region_normalized(bounds, window), 'title_id': t['id'], 'y_top': t['y'], 'y_bottom': lower})
    rows = []
    for anchor in labels:
        tag = anchor['text'].strip()
        if not re.fullmatch(r'(?:[A-ZĐ]{1,3}\d+(?:[./-][A-Z0-9]+)?|DP)', tag, re.I):
            continue
        near = [r for r in labels if abs(r['y']-anchor['y']) <= max(r['height'],anchor['height'],1)*1.6]
        ratings = [r for r in near if re.match(r'^(?:MCCB|MCB|RCBO|RCCB|ACB|CB)[ -]', plain(r['text']))]
        if len(ratings) != 1:
            continue  # Ambiguous rows must not establish a rating.
        candidates = [p for p in panels if p['y_bottom'] <= anchor['y'] <= p['y_top']]
        panel = min(candidates, key=lambda p:p['y_top']-anchor['y']) if candidates else None
        rows.append({'id': anchor['id'], 'tag': tag, 'panel': panel['title'] if panel else '',
                     'rating': ratings[0]['text'], 'rating_id': ratings[0]['id'],
                     'x': anchor['x'], 'y': anchor['y']})
    bound_ids = {r['rating_id'] for r in rows}
    for label in labels:
        if label['id'] in bound_ids or not re.match(r'^(?:MCCB|MCB|RCBO|RCCB|ACB|CB)[ -]', plain(label['text'])):
            continue
        candidates = [p for p in panels if p['y_bottom'] <= label['y'] <= p['y_top']]
        panel = min(candidates, key=lambda p:p['y_top']-label['y']) if candidates else None
        rows.append({'id':label['id'],'tag':'','panel':panel['title'] if panel else '',
                     'rating':label['text'],'rating_id':label['id'],'x':label['x'],'y':label['y']})
    from app.services.ingestion.cad_viewports import schematic_sheet_windows
    return {'bounds': bounds, 'labels': labels, 'rows': rows, 'panels': panels,
            'discovery_regions': schematic_sheet_windows(doc, labels, bounds)}


def cad_evidence(path, region=None):
    path = Path(path).resolve(); stat = path.stat()
    data = deepcopy(_metadata(str(path),stat.st_mtime_ns,stat.st_size))
    if data['bounds'] is None:
        return data
    left,bottom,right,top = region_world(data['bounds'],region)
    data['labels'] = [r for r in data['labels'] if left<=r['x']<=right and bottom<=r['y']<=top]
    data['rows'] = [r for r in data['rows'] if left<=r['x']<=right and bottom<=r['y']<=top]
    data['view_bounds'] = [left,bottom,right,top]
    data['region'] = region
    return data


def cad_transcript(evidence, max_chars=55000):
    # Original text only; never synthesize incomers, device counts, or ratings.
    lines = ['Nhãn CAD nguyên văn; tọa độ chỉ để định vị tương đối, không phải kích thước chính xác.']
    lines += [f"{r['id']} X={r['x']:g} Y={r['y']:g}: {r['text']}" for r in evidence['labels']]
    lines += ['Hàng nhãn xác định không mơ hồ: '+str(evidence['rows'])]
    result='\n'.join(lines)
    return result[:max_chars]+ ('\n[TRUNCATED: cần đọc vùng nhỏ hơn]' if len(result)>max_chars else '')


def signature(text):
    text=plain(text).replace(',', '.')
    result={}
    for value,unit in re.findall(r'(?<![\w.])(\d+(?:\.\d+)?)\s*(KA|MA|AT|A|V|KV|P)(?!\w)',text):
        canonical_unit = 'A' if unit == 'AT' else unit
        result.setdefault(canonical_unit,set()).add(float(value))
    return result


def audit_cad_ratings(evidence, devices):
    """Check only uniquely bound label rows. A blurry visual read cannot override them."""
    issues=[]; checked=[]
    for d in devices:
        # A model may quote the correct ratio and still rewrite it in spec.
        # Compare only labels actually present in this selected source region.
        quote = str(d.get('observed_text') or d.get('evidence') or '')
        referenced = [r['text'] for r in evidence['labels'] if plain(r['text']) in plain(quote)]
        ratio_pattern = r'(?<!\d)(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*A?'
        ratios = {m for text in referenced for m in re.findall(ratio_pattern, text, re.I)}
        actual_ratios = set(re.findall(ratio_pattern, str(d.get('spec') or ''), re.I))
        if len(ratios) == 1 and actual_ratios and not actual_ratios.issubset(ratios):
            issues.append(f"{d.get('tag') or d.get('name')}: tỷ số nhãn CAD được trích là {next(iter(ratios))}, khác thông số {d.get('spec')}.")
        panel=plain(d.get('panel_code') or d.get('panel') or '')
        ids=set(d.get('source_evidence_ids') or [])
        choices=[r for r in evidence['rows'] if ids.intersection({r['id'],r['rating_id']})
                 and (not panel or panel in plain(r['panel']))]
        if not choices:
            match=re.search(r'\b([A-Z]{1,3}\d+|DP)\b',plain(d.get('tag','')))
            if match:
                choices=[r for r in evidence['rows'] if plain(r['tag'])==match[1]
                         and (not panel or panel in plain(r['panel']))]
            elif any(term in plain(d.get('tag','')) for term in ('TONG','INCOMER','DAU VAO')):
                choices=[r for r in evidence['rows'] if not r['tag'] and panel and panel in plain(r['panel'])]
        if len(choices)!=1:
            continue
        row=choices[0]; expected=signature(row['rating']); actual=signature(str(d.get('name',''))+' '+str(d.get('spec','')))
        checked.append({'tag':row['tag'],'panel':row['panel'],'rating':row['rating'],'source_id':row['rating_id']})
        for unit,values in actual.items():
            if unit in expected and not values.issubset(expected[unit]):
                issues.append(f"{d.get('panel_code','')} / {row['tag']}: nhãn {row['rating_id']} ghi nguyên văn {row['rating']}; không được đổi thành {d.get('spec','')}.")
    return {'passed':not issues,'issues':issues,'checked':checked}


@lru_cache(maxsize=8)
def _cad_rect_frames(path, mtime, size):
    """Extract axis-aligned rectangular LWPOLYLINE cabinet frames (including unclosed 4-pt boxes)."""
    import ezdxf
    doc = ezdxf.readfile(path)
    frames = []
    for poly in doc.modelspace().query('LWPOLYLINE'):
        try:
            if any(p[0] for p in poly.get_points('b')):
                continue
            pts = list(poly.get_points('xy'))
            if len(pts) not in (4, 5):
                continue
            if not poly.closed and len(pts) == 4:
                # 4-vertex closed-looking box or U-frame; verify all segments are axis-aligned
                xs = sorted({round(float(p[0]), 2) for p in pts})
                ys = sorted({round(float(p[1]), 2) for p in pts})
            else:
                xs = sorted({round(float(p[0]), 2) for p in pts})
                ys = sorted({round(float(p[1]), 2) for p in pts})
            if len(xs) != 2 or len(ys) != 2 or xs[1] <= xs[0] or ys[1] <= ys[0]:
                continue
            frames.append((float(xs[0]), float(ys[0]), float(xs[1]), float(ys[1])))
        except (ValueError, TypeError):
            continue
    return frames


def refine_cad_panel_region(cad_path, region, viewport=None):
    """Expand a CAD panel crop to enclose full cabinet boxes & partially clipped CAD labels, and trim empty sky."""
    path = Path(cad_path).resolve()
    stat = path.stat()
    meta = _metadata(str(path), stat.st_mtime_ns, stat.st_size)
    bounds = meta.get('bounds')
    if not bounds:
        return validate_region(region)
    reg = validate_region(region)
    if not reg:
        return None
    wx1, wy1, wx2, wy2 = region_world(bounds, reg)
    vp_world = region_world(bounds, viewport) if viewport else bounds
    vw = max(vp_world[2] - vp_world[0], 1.0)
    vh = max(vp_world[3] - vp_world[1], 1.0)
    rw = max(wx2 - wx1, 1.0)

    # 1. If the proposed box hits a rectangular cabinet frame (width < 55% sheet),
    # enclose the entire cabinet frame (including upper ATS/Fuse/0-500V & incoming label)
    # without swallowing neighboring cabinets.
    frames = _cad_rect_frames(str(path), stat.st_mtime_ns, stat.st_size)
    matched_frames = []
    for bx1, by1, bx2, by2 in frames:
        bw, bh = bx2 - bx1, by2 - by1
        if bw <= 0 or bh <= 0 or bw >= vw * 0.55 or bh >= vh * 0.85:
            continue
        if bw < vw * 0.03 and bh < vh * 0.03:
            continue
        overlap_x = max(0.0, min(wx2, bx2) - max(wx1, bx1))
        overlap_y = max(0.0, min(wy2, by2) - max(wy1, by1))
        # Match either intersecting frames or a frame sitting directly above the clipped feeders
        directly_above = overlap_x >= min(bw, rw) * 0.55 and by1 >= wy2 - bh * 0.25 and by1 <= wy2 + bh * 0.85
        if (overlap_x >= min(bw, rw) * 0.55 and overlap_y > 0) or directly_above:
            matched_frames.append((bx1, by1, bx2, by2))
    # Keep outermost cabinet frames (drop nested title/ATS boxes inside a cabinet).
    outer_matched = [
        f for f in matched_frames
        if not any(
            o != f and o[0] <= f[0] and o[1] <= f[1] and o[2] >= f[2] and o[3] >= f[3]
            for o in matched_frames
        )
    ]
    matched_frames = outer_matched
    if len(matched_frames) == 1:
        bx1, by1, bx2, by2 = matched_frames[0]
        bw, bh = bx2 - bx1, by2 - by1
        pad_f = max(bw * 0.04, bh * 0.06)
        # Snap horizontally around the cabinet box (do not keep huge empty space outside it)
        wx1 = min(wx1, bx1 - pad_f)
        if (bx1 - wx1) > bw * 0.45:
            wx1 = bx1 - pad_f
        wx2 = max(wx2, bx2 + pad_f)
        if (wx2 - bx2) > bw * 0.45:
            wx2 = bx2 + pad_f
        wy1 = min(wy1, by1 - pad_f)
        wy2 = max(wy2, by2 + bh * 0.35)
        # Do not spill horizontally into neighboring separated cabinet frames
        for ox1, oy1, ox2, oy2 in frames:
            obw, obh = ox2 - ox1, oy2 - oy1
            if (ox1, oy1, ox2, oy2) == matched_frames[0] or obw >= vw * 0.55 or obh < vh * 0.03:
                continue
            if ox1 >= bx2 and ox1 < wx2:
                wx2 = max(bx2 + pad_f * 0.5, min(wx2, (bx2 + ox1) * 0.5))
            elif ox2 <= bx1 and ox2 > wx1:
                wx1 = min(bx1 - pad_f * 0.5, max(wx1, (bx1 + ox2) * 0.5))

    # 2. Enclose any CAD label that partially crosses the crop border so text is never sliced.
    for lbl in meta.get('labels') or []:
        b = lbl.get('bounds') or [lbl['x'], lbl['y'], lbl['x'] + len(lbl['text']) * lbl['height'] * 0.8, lbl['y'] + lbl['height']]
        lx1, ly1, lx2, ly2 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
        lh = max(float(lbl.get('height') or 0), ly2 - ly1, 1.0)
        if lx1 < wx2 and lx2 > wx1 and ly1 < wy2 and ly2 > wy1:
            # Skip oversized zone titles far away vertically unless clearly part of the panel
            if matched_frames and lh > (matched_frames[0][3] - matched_frames[0][1]) * 0.28:
                continue
            wx1 = min(wx1, lx1 - lh * 0.8)
            wx2 = max(wx2, lx2 + lh * 0.8)
            wy1 = min(wy1, ly1 - lh * 0.8)
            wy2 = max(wy2, ly2 + lh * 0.8)

    # 3. Trim dead whitespace inside [wy1..wy2] if all inside labels end well above/below edge.
    inside_lbls = [
        lbl for lbl in (meta.get('labels') or [])
        if wx1 <= lbl['x'] <= wx2 and wy1 <= lbl['y'] <= wy2
    ]
    if inside_lbls:
        ly_min = min((lbl.get('bounds') or [0, lbl['y'], 0, lbl['y']])[1] for lbl in inside_lbls)
        ly_max = max((lbl.get('bounds') or [0, lbl['y'], 0, lbl['y']])[3] for lbl in inside_lbls)
        if matched_frames:
            ly_min = min(ly_min, min(f[1] for f in matched_frames))
            ly_max = max(ly_max, max(f[3] for f in matched_frames))
        l_span = max(ly_max - ly_min, 1.0)
        if (ly_min - wy1) > (wy2 - wy1) * 0.25:
            wy1 = ly_min - l_span * 0.06
        if (wy2 - ly_max) > (wy2 - wy1) * 0.25:
            wy2 = ly_max + l_span * 0.08

    wx1 = max(vp_world[0], wx1)
    wy1 = max(vp_world[1], wy1)
    wx2 = min(vp_world[2], wx2)
    wy2 = min(vp_world[3], wy2)
    if wx2 <= wx1 or wy2 <= wy1:
        return reg
    return validate_region(region_normalized(bounds, [wx1, wy1, wx2, wy2]))
