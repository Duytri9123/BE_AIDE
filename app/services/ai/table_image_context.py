"""Keep photographed circuit rows together without counting overlap twice."""
import math
import re


_BREAKER_LABEL = re.compile(
    r'(MCCB|MCB|RCBO|RCCB|ACB)[ -]*(\dP(?:\+N)?)[ -]*(\d+(?:[.,]\d+)?AT?)'
    r'(?:[ -]*\d+(?:[.,]\d+)?KA)?(?:[ -]*\d+(?:[.,]\d+)?MA)?',
)


def printed_breaker_rows(text_rows, slope, image_size):
    """Pair a repeated column of printed lộ IDs with the breaker labels beside it."""
    from app.services.ingestion.cad_source_evidence import plain

    width, height = image_size
    tags, ratings = [], []
    for polygon, text, confidence in text_rows:
        if not polygon or float(confidence) < .50:
            continue
        x = sum(point[0] for point in polygon) / len(polygon) / width
        y = sum(point[1] for point in polygon) / len(polygon) / height - (slope or 0) * x
        value = plain(text).strip()
        if re.fullmatch(r'(?:[A-Z]{1,3}\d{1,3}|DP)', value):
            tags.append((value, x, y))
        elif float(confidence) >= .75 and _BREAKER_LABEL.fullmatch(value):
            ratings.append((value, x, y))
    anchored = []
    for tag, x, y in tags:
        if sum(other == tag for other, _, _ in tags) != 1:
            continue
        if sum(abs(x - tag_x) <= .035 for _, tag_x, _ in tags) < 3:
            continue
        candidates = sorted((abs(y - rating_y), index, rating) for index, (rating, rating_x, rating_y)
                            in enumerate(ratings) if .08 < x - rating_x < .45 and abs(y - rating_y) < .045
                            and sum(abs(rating_x - column_x) <= .055 for _, column_x, _ in ratings) >= 3)
        if candidates and (len(candidates) == 1 or candidates[1][0] - candidates[0][0] >= .012):
            _, index, rating = candidates[0]
            anchored.append((tag, index, rating))
    return [(tag, rating) for tag, index, rating in anchored
            if len(anchored) >= 3 and sum(other_index == index for _, other_index, _ in anchored) == 1]


def recover_feeder_tags(image, text_rows, slope, expected):
    """Read only an empty tag cell beside an independently read breaker label."""
    from statistics import median
    from app.services.ingestion.cad_source_evidence import plain
    width, height = image.size
    entries = []
    for polygon, text, confidence in text_rows:
        if not polygon or float(confidence) < .50:
            continue
        x = sum(p[0] for p in polygon)/len(polygon)/width
        y = sum(p[1] for p in polygon)/len(polygon)/height-(slope or 0)*x
        entries.append((plain(text).strip(),x,y,float(confidence)))
    tags = {tag: [(x,y) for label,x,y,_ in entries if label==tag] for tag,_ in expected}
    ratings = [(label,x,y) for label,x,y,q in entries if q>=.75 and _BREAKER_LABEL.fullmatch(label)]
    pairs = []
    used = set()
    for tag, rating in expected:
        if len(tags[tag]) != 1:
            continue
        tx,ty = tags[tag][0]
        hits = sorted((abs(ty-y),i,x,y) for i,(text,x,y) in enumerate(ratings)
                      if text==rating and .08<tx-x<.45 and abs(ty-y)<.045)
        if hits:
            _,i,x,y=hits[0]
            pairs.append((tx,ty,x,y))
            used.add(i)
    if len(pairs)<3:
        return text_rows
    tag_x=median(p[0] for p in pairs)
    rating_x=median(p[2] for p in pairs)
    offset=median(p[1]-p[3] for p in pairs)
    missing=[(x,y) for i,(_,x,y) in enumerate(ratings) if i not in used and abs(x-rating_x)<.065
             and all(abs(y+offset-p[1])>.034 for p in pairs)]
    if not 1<=len(missing)<=2:
        return text_rows
    recovered=list(text_rows)
    for _, ry in missing:
        cy=ry+offset+(slope or 0)*tag_x
        x0=max(0,round((tag_x-.027)*width)); x1=min(width,round((tag_x+.027)*width))
        y0=max(0,round((cy-.027)*height)); y1=min(height,round((cy+.027)*height))
        if x1<=x0 or y1<=y0:
            continue
        local=image.crop((x0,y0,x1,y1))
        found,_=read_panel_text(local)
        matches=[(polygon,plain(text).strip(),confidence) for polygon,text,confidence in found
                 if polygon and float(confidence)>=.45 and re.fullmatch(r'(?:[A-Z]{1,3}\d{1,3}|DP)',plain(text).strip())
                 and plain(text).strip() not in tags]
        if len(matches)==1:
            polygon,tag,confidence=matches[0]
            recovered.append(([[x+x0,y+y0] for x,y in polygon],tag,max(.50,float(confidence))))
            tags[tag]=[]
    return recovered


def printed_breaker_issues(expected, rows):
    from app.services.ingestion.cad_source_evidence import plain, signature

    issues = []
    for tag, label in expected:
        kind, poles, _ = _BREAKER_LABEL.fullmatch(label).groups()
        candidates = [row for row in rows if plain(row.get('tag') or '').strip() == tag
                      and re.search(r'\b(?:MCB|MCCB|RCBO|RCCB|ACB)\b',
                                    plain(f"{row.get('category', '')} {row.get('name', '')}"))]
        actual = [
            row for row in candidates
            if re.search(r'\b' + kind + r'\b', plain(f"{row.get('category', '')} {row.get('name', '')}"))
            and str(row.get('quantity', 1)) in {'1', '1.0'}
            and ('+N' not in poles or '+N' in plain(row.get('spec') or '').replace(' ', ''))
            and signature(row.get('spec') or '') == signature(label)
        ]
        if len(candidates) != 1 or len(actual) != 1:
            issues.append(f'Lộ {tag}: nhãn trên ảnh ghi {label}; cần đúng một dòng thiết bị khớp nhãn.')
    return issues


def printed_starter_rows(text_rows, breaker_rows, slope, image_size):
    """Bind an explicit DOL label to a unique feeder in the adjacent column."""
    from app.services.ingestion.cad_source_evidence import plain

    width, height = image_size
    feeder_tags = {tag for tag, _ in breaker_rows}
    feeders, starters = [], []
    for polygon, text, confidence in text_rows:
        if not polygon or float(confidence) < .50:
            continue
        label = plain(text).strip()
        xs, ys = zip(*polygon)
        x = sum(xs) / len(xs) / width
        y = sum(ys) / len(ys) / height - (slope or 0) * x
        box = [round(min(ys) / height * 1000), round(min(xs) / width * 1000),
               round(max(ys) / height * 1000), round(max(xs) / width * 1000)]
        if label in feeder_tags:
            feeders.append((label, x, y, box))
        elif label == 'DOL' and float(confidence) >= .65:
            starters.append((x, y, box))

    candidates = []
    for x, y, box in starters:
        matches = [(tag, tag_box) for tag, tx, ty, tag_box in feeders
                   if .015 < tx - x < .15 and abs(y - ty) <= .025]
        if len(matches) == 1:
            tag, tag_box = matches[0]
            candidates.append((tag, box, tag_box))
    return {tag: {'text_box_2d': box, 'tag_box_2d': tag_box}
            for tag, box, tag_box in candidates
            if sum(other == tag for other, _, _ in candidates) == 1}


def printed_panel_labels(text_rows, breaker_rows):
    """Explicit labels outside the outlet breaker column in a recognized schedule."""
    from app.services.ingestion.cad_source_evidence import plain

    outside_ratings = set()
    phase_groups = {}
    phase_color_complete = set()
    starter_labels = set()
    outlet_ratings = {rating for _, rating in breaker_rows}
    for polygon, text, confidence in text_rows:
        if not polygon or float(confidence) < .65:
            continue
        label = plain(text).strip()
        if _BREAKER_LABEL.fullmatch(label) and label.startswith(('MCCB', 'ACB')) and label not in outlet_ratings:
            outside_ratings.add(label)
        group = re.fullmatch(r'([2-4])X(\d+(?:[.,]\d+)?)A[- ]?(\d+)V(DVX|DV)', label.replace(' ', ''))
        if group:
            key = (int(group[1]), f'{group[2]}A-{group[3]}V')
            if group[4] == 'DVX':
                phase_color_complete.add(key)
            else:
                # OCR can miss the last narrow X. Extend the local crop into
                # that adjacent position; only the image audit may count it.
                x1, x2 = min(p[0] for p in polygon), max(p[0] for p in polygon)
                extension = (x2-x1)*.22
                polygon = [[x+extension if x == x2 else x,y] for x,y in polygon]
            phase_groups.setdefault(key, []).append(polygon)
        if label == 'DOL':
            starter_labels.add(round(sum(point[1] for point in polygon) / len(polygon) / 25))
    phase_group = next(iter(phase_groups)) if len(phase_groups) == 1 else None
    return {
        'breaker': next(iter(outside_ratings)) if len(outside_ratings) == 1 else None,
        'phase_group': phase_group,
        'phase_group_polygon': phase_groups[phase_group][0] if phase_group and len(phase_groups[phase_group]) == 1 else None,
        'phase_color_labels_complete': phase_group in phase_color_complete,
        'dol_count': len(starter_labels),
    }


def restore_printed_starters(part, anchors):
    """Preserve explicitly labeled assemblies without guessing their components."""
    from app.services.ingestion.cad_source_evidence import plain

    rows, boxes = part['devices'], part['boxes']
    starters = {index: row for index, row in enumerate(rows) if is_printed_dol(row)}
    for index, row in starters.items():
        raw_tag = plain(row.get('tag') or '').strip()
        tag = re.sub(r'^DOL[\s-]+|[\s-]+DOL$', '', raw_tag)
        if tag in anchors:
            row['tag'] = tag
        if row.get('tag'):
            continue
        # A detected position can tie a tagless candidate to the exact printed label.
        matches = set()
        for box in boxes:
            if str(box.get('device_id')) != str(index):
                continue
            region = box.get('text_box_2d') or box.get('symbol_box_2d')
            if not region:
                continue
            for tag, anchor in anchors.items():
                y1, x1, y2, x2 = anchor['text_box_2d']
                if (region[0] <= (y1 + y2) / 2 <= region[2]
                        and region[1] <= (x1 + x2) / 2 <= region[3]):
                    matches.add(tag)
        if len(matches) == 1:
            row['tag'] = matches.pop()
            row.setdefault('location', f"Lộ {row['tag']}")
    for row in starters.values():
        if plain(row.get('tag') or '') in anchors:
            observations = row.get('source_observations') or {}
            row['source_observations'] = {**observations, 'printed_starter_label_only': True}
            loads = {other['connected_load'] for other in rows if other is not row
                     and not is_printed_dol(other) and plain(other.get('tag') or '') == plain(row.get('tag') or '')
                     and other.get('connected_load')}
            if len(loads) == 1:
                load = next(iter(loads))
                current = plain(row.get('connected_load') or '').strip()
                if not current or current in plain(load):
                    row['connected_load'] = load
    for tag, anchor in anchors.items():
        if any(plain(row.get('tag') or '') == tag for row in starters.values()):
            continue
        # An unassigned visual candidate could be this same assembly.
        if any(not row.get('tag') for row in starters.values()):
            continue
        loads = {row['connected_load'] for row in rows
                 if plain(row.get('tag') or '') == tag and row.get('connected_load')}
        rows.append({
            'name': 'Bộ khởi động trực tiếp', 'category': 'DOL', 'tag': tag, 'observed_text': 'DOL',
            'quantity': 1, 'unit': 'Bộ', 'record_kind': 'assembly', 'location': f'Lộ {tag}',
            'connected_load': next(iter(loads)) if len(loads) == 1 else None,
            'source_observations': {'printed_starter_label_only': True, 'source_checks': [
                {'field': 'tag', 'value': tag, 'observed_text': f'DOL · {tag}', 'verification_status': 'ocr_same_row'},
            ]},
        })
        boxes.append({'device_id': str(len(rows) - 1), **anchor})


def is_printed_dol(row):
    from app.services.ai.motor_starter_context import is_direct_starter_label

    category = str(row.get('category') or '').upper().strip()
    return category == 'DOL' or (
        not re.search(r'\b(?:MCB|MCCB|RCBO|RCCB|ACB|CONTACTOR|FUSE|RELAY)\b', category)
        and is_direct_starter_label(row))


def printed_panel_issues(labels, rows):
    from app.services.ingestion.cad_source_evidence import plain, signature

    issues = []
    expected_breaker = labels['breaker']
    if expected_breaker:
        kind = _BREAKER_LABEL.fullmatch(expected_breaker)[1]
        matches = [r for r in rows if re.search(r'\b' + kind + r'\b', plain(f"{r.get('category', '')} {r.get('name', '')}"))
                   and signature(r.get('spec') or '') == signature(expected_breaker)]
        if len(matches) != 1 or str(matches[0].get('quantity', 1)) not in {'1', '1.0'}:
            issues.append(f'Nhãn aptomat ngoài các lộ nhánh ghi {expected_breaker}; cần đối chiếu đúng loại và thông số.')
    group = labels['phase_group']
    if group:
        quantity, rating = group
        group_prefix = re.compile(rf'^\s*{quantity}\s*[x×]\s*', re.I)
        fuses = [r for r in rows if plain(r.get('category') or '') == 'FUSE'
                 and signature(group_prefix.sub('', r.get('spec') or '')) == signature(rating)]
        lamps = [r for r in rows if plain(r.get('category') or '') in {'PILOT_LIGHT', 'PILOT LIGHT', 'LIGHT', 'INDICATOR'}]
        if sum(int(r['quantity']) for r in fuses if str(r.get('quantity')).isdigit()) < quantity:
            issues.append(f'Nhãn cụm báo pha ghi {quantity}x{rating}; cần xác minh và tách riêng các cầu chì.')
        if sum(int(r['quantity']) for r in lamps if str(r.get('quantity')).isdigit()) < quantity:
            issues.append(f'Cụm Đ–V–X trên nguồn có {quantity} đèn pha; cần đối chiếu và tách riêng khỏi cầu chì.')
    dol_rows = labels.get('dol_rows', {})
    count = max(labels['dol_count'], len(dol_rows))
    if count:
        starters = [r for r in rows if is_printed_dol(r)]
        if len(starters) != count:
            issues.append(f'Nguồn ghi {count} vị trí DOL; cần giữ riêng từng bộ và đúng lộ của nó.')
        for tag in dol_rows:
            matched = [r for r in starters if plain(r.get('tag') or '') == tag]
            if len(matched) != 1 or str(matched[0].get('quantity', 1)) not in {'1', '1.0'}:
                issues.append(f'Lộ {tag}: cần đúng một bộ khởi động theo nhãn DOL trên ảnh.')
    return issues


def complete_printed_inventory(expected, labels, rows):
    """Require every supported row and explicit group count to agree with OCR."""
    if len(expected) < 3 or not labels.get('breaker') or not labels.get('phase_group'):
        return False
    if printed_breaker_issues(expected, rows) or printed_panel_issues(labels, rows):
        return False
    if labels.get('dol_count') != len(labels.get('dol_rows', {})):
        return False
    from collections import Counter

    quantities = Counter()
    for row in rows:
        category = str(row.get('category') or '').upper().replace('_', ' ')
        if category in {'LIGHT', 'PILOT LIGHT', 'INDICATOR'}:
            category = 'LIGHT'
        if is_printed_dol(row):
            category = 'DOL'
        quantities[category] += row.get('quantity') or 0
    counts = Counter(_BREAKER_LABEL.fullmatch(label)[1] for _, label in expected)
    counts[_BREAKER_LABEL.fullmatch(labels['breaker'])[1]] += 1
    count, _ = labels['phase_group']
    counts.update({'FUSE': count, 'LIGHT': count})
    if labels['dol_count']:
        counts['DOL'] = labels['dol_count']
    return quantities == counts


def locate_phase_group(image, labels):
    """Read the explicit fuse multiplier and three aligned circular lamp symbols."""
    import cv2
    import numpy as np

    if not labels.get('phase_group_polygon') or labels['phase_group'][0] != 3:
        return None
    xs, ys = zip(*labels['phase_group_polygon'])
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    width, height = right-left, bottom-top
    if height < 8:
        return None
    x0, y0 = max(0, round(left-width*.1)), max(0, round(top-height))
    x1, y1 = min(image.width, round(right+width*.15)), min(image.height, round(bottom+height*1.8))
    gray = np.asarray(image.crop((x0,y0,x1,y1)).convert('L'))
    circles = cv2.HoughCircles(cv2.GaussianBlur(gray,(5,5),1), cv2.HOUGH_GRADIENT, dp=1.1,
        minDist=max(8,height*.95), param1=90, param2=19,
        minRadius=max(3,round(height*.28)), maxRadius=max(4,round(height*.72)))
    if circles is None:
        return None
    found = sorted((float(x+x0), float(y+y0), float(r)) for x,y,r in circles[0]
                   if x+x0 > left+width*.36 and bottom+height*.15 < y+y0 < bottom+height*1.2)
    if len(found) != 3:
        return None
    gaps = [found[i+1][0]-found[i][0] for i in range(2)]
    radii = [p[2] for p in found]
    if (max(p[1] for p in found)-min(p[1] for p in found) > height*.25
            or max(gaps) > min(gaps)*1.35 or max(radii)>min(radii)*1.4):
        return None
    return found


def schedule_review_notes(issues, rows):
    """Separate design questions from claims about visible hardware."""
    from app.services.ingestion.cad_source_evidence import plain

    blocking, notes = [], []
    for issue in issues or []:
        reason = plain(str(issue.get('reason') or ''))
        field = issue.get('field')
        positions = issue.get('device_indices') or []
        referenced = [rows[i] for i in positions if type(i) is int and 0 <= i < len(rows)]
        dol = bool(referenced) and all(is_printed_dol(r) for r in referenced)
        conditional = bool(re.search(r'\b(?:NEU CO|CO THE|CHUA THAY|KHONG THAY|KHONG GHI|CHUA GHI|CHUA CO THONG TIN|CAN KIEM TRA XEM|CAN KIEM TRA TREN SO DO|CAN XAC NHAN|NEU NGUON|NEU TREN SO DO|THUONG|KHONG THE HIEN|CAN RA SOAT)\b', reason))
        no_source_quote = not str(issue.get('source_text') or '').strip()
        dol_design_request = dol and field in {'spec', 'accompanying_accessories'} and bool(
            re.search(r'\b(?:THIEU|CHUA|CAN)\b', reason)) and not re.search(r'\b(?:SAI|TRUNG|THUA)\b', reason)
        dol_component_request = dol and field in {'devices', 'quantity'} and bool(
            re.search(r'\b(?:THIEU|CHUA|CAN)\b', reason)) and bool(
            re.search(r'\b(?:CONTACTOR|KHOI DONG TU|RO LE NHIET|OVERLOAD RELAY|NUT NHAN)\b', reason)
        ) and not re.search(r'\b(?:SAI|TRUNG|THUA)\b', reason)
        functional_block = field == 'devices' and bool(re.search(
            r"THIEU THIET BI\s*:\s*['\" ]*MACH DIEU KHIEN\b", reason)) and not re.search(
            r'\b(?:MCB|MCCB|CONTACTOR|RELAY|TIMER|NUT NHAN|CAU CHI)\b', reason)
        dol_category_request = dol and field == 'category' and bool(
            re.search(r'\b(?:DOL_STARTER|MOTOR_STARTER|ASSEMBLY)\b', reason))
        design_gap = no_source_quote and (
            functional_block or dol_design_request or dol_component_request or dol_category_request
            or (field in {'spec', 'quantity', 'accompanying_accessories', 'devices'} and dol and conditional)
            or (field == 'accompanying_accessories' and conditional)
            or (field in {'spec', 'category', 'devices', 'quantity'} and conditional and (
                re.search(r'\b(?:MACH DIEU KHIEN|TIMER|NGUON DC|NUT NHAN|CONTACTOR|DEN BAO PHA|DOL)\b', reason)))
            or (field == 'quantity' and conditional and bool(re.search(r'\b(?:DA GHI DUNG|SO LUONG DUNG|QUANTITY=3|DUNG QUANTITY)\b', reason)))
            or (field == 'category' and bool(re.search(r'\b(?:PILOT_LIGHT|INDICATOR_LIGHT)\b', reason)))
        )
        if design_gap and not issue.get('processing_interrupted'):
            notes.append({**issue, 'basis': 'technical_analysis', 'verification_only': True})
        elif no_source_quote and referenced and field in {'spec', 'quantity'} and not issue.get('processing_interrupted'):
            # This runs only after exact per-lộ / group OCR counts matched the
            # inventory. Keep an unsupported critic disagreement for review.
            notes.append({**issue, 'basis': 'printed_inventory_dispute', 'verification_only': True})
        else:
            blocking.append(issue)
    return blocking, notes


def seed_schedule_crops(part, text_rows, slope, image_size, expected, labels, *, image=None):
    """Use printed label positions in the actual rectified raster, not model coordinates."""
    from app.services.ingestion.cad_source_evidence import plain
    from app.services.ai.schedule_crop_geometry import box_points, enclosing_quad, local_wire_geometry, quad_box

    width, height = image_size
    entries = []
    polygons = {}
    literal_text = {}
    for polygon, text, confidence in text_rows:
        if not polygon or float(confidence) < .50:
            continue
        xs, ys = zip(*polygon)
        box = [round(min(ys)*1000/height), round(min(xs)*1000/width),
               round(max(ys)*1000/height), round(max(xs)*1000/width)]
        entries.append((plain(text).strip(), box))
        polygons[tuple(box)] = [[float(x)*1000/width, float(y)*1000/height] for x,y in polygon]
        literal_text[tuple(box)] = str(text).strip()
    def center(box):
        x = (box[1]+box[3])/2
        return (box[0]+box[2])/2 - (slope or 0)*x
    by_tag = {tag: [box for text, box in entries if text == tag] for tag, _ in expected}
    by_tag = {tag: boxes[0] for tag, boxes in by_tag.items() if len(boxes) == 1}
    # Infer the load column from several distinct feeders with source-matched
    # labels. A blank-load row may then retain its own visible reserve label.
    from difflib import SequenceMatcher
    from statistics import median
    def match_load(tag_box, label):
        key = re.sub(r'[^A-Z0-9]', '', plain(label or ''))
        if not key:
            return None
        loads = []
        for text, box in entries:
            if box[1] <= tag_box[3]+150 or abs(center(box)-center(tag_box)) >= 25:
                continue
            literal = re.sub(r'[^A-Z0-9]', '', text)
            score = 1.0 if len(key) >= 4 and key in literal else SequenceMatcher(None, key, literal).ratio()
            loads.append((score, box))
        loads.sort(key=lambda item: item[0], reverse=True)
        if loads and loads[0][0] >= .68 and (len(loads)==1 or loads[0][0]-loads[1][0]>.08):
            return loads[0][1]
        return None

    load_anchors = {}
    for row in part['devices']:
        tag = plain(row.get('tag') or '').strip()
        if tag in by_tag and row.get('connected_load'):
            found = match_load(by_tag[tag], row['connected_load'])
            if found:
                load_anchors[tag] = found[1]
    load_column = median(load_anchors.values()) if len(load_anchors)>=3 else None
    expected = dict(expected)
    circles = locate_phase_group(image, labels) if image is not None and labels.get('phase_group') else None
    def padded(box, y, x):
        return [max(0, box[0]-y), max(0, box[1]-x), min(1000, box[2]+y), min(1000, box[3]+x)]
    def caption_slope(box):
        points = polygons.get(tuple(box)) or []
        if len(points) == 4:
            sides = [(points[b][1]-points[a][1])/(points[b][0]-points[a][0])
                     for a,b in ((0,1),(3,2)) if points[b][0]-points[a][0]>4]
            if sides and abs(sum(sides)/len(sides))<.35:
                return sum(sides)/len(sides)
        return slope or 0.0
    replaced = set()
    proposals = []
    for index, row in enumerate(part['devices']):
        tag = plain(row.get('tag') or '').strip()
        category = str(row.get('category') or '').upper().replace('_', ' ')
        tag_box = by_tag.get(tag)
        rating_box = None
        symbol = None
        reference_box = None
        local_slope = slope or 0.0
        if is_printed_dol(row) and tag in labels.get('dol_rows', {}):
            rating_box = labels['dol_rows'][tag]['text_box_2d']
            local_slope = caption_slope(rating_box)
            # The printed word sits inside a physical rectangular starter block.
            # Its frame extends farther vertically than the OCR text bounds.
            symbol = padded(rating_box, max(13, round((rating_box[2]-rating_box[0])*.48)), 6)
        elif tag_box and tag in expected:
            matches = [box for text, box in entries if text == expected[tag]
                       and 80 < (tag_box[1]+tag_box[3]-box[1]-box[3])/2 < 450
                       and abs(center(box)-center(tag_box)) < 45]
            matches.sort(key=lambda box: abs(center(box)-center(tag_box)))
            if matches and (len(matches) == 1 or abs(center(matches[1])-center(tag_box))
                            - abs(center(matches[0])-center(tag_box)) >= 12):
                rating_box = matches[0]
                local_slope = caption_slope(rating_box)
                # Rating caption and the switch immediately below occupy the same feeder band.
                gaps = [abs(center(b)-center(tag_box)) for b in by_tag.values() if b != tag_box]
                gap = min(gaps, default=65)
                depth = min(46, gap*.64) if category in {'RCBO','RCCB'} else min(35, gap*.50)
                next_captions = [box[0] for text, box in entries if _BREAKER_LABEL.fullmatch(text)
                                 and abs(box[1]-rating_box[1])<30 and box[0]>rating_box[2]]
                bottom = min(1000, round((tag_box[0]+tag_box[2])/2 + depth),
                             min(next_captions, default=1003)-3)
                if image is not None:
                    local_slope, wire_y = local_wire_geometry(image, rating_box,
                        min(next_captions, default=1000), local_slope)
                    if wire_y is not None:
                        glyph_depth = (rating_box[2]-rating_box[0]) * (1.10 if category in {'RCBO','RCCB'} else .48)
                        bottom = max(bottom, min(1000, min(next_captions, default=1003)-3,
                                                math.ceil(wire_y+glyph_depth)))
                symbol = [max(0, rating_box[0]-1), max(0, rating_box[1]-6),
                          max(rating_box[2], bottom),
                          min(1000, rating_box[3]+5)]
        elif category in {'ACB', 'MCCB'} and labels.get('breaker'):
            matches = [box for text, box in entries if text == labels['breaker']]
            if len(matches) == 1:
                rating_box = matches[0]
                local_slope = caption_slope(rating_box)
                label_h = rating_box[2]-rating_box[0]
                if image is not None:
                    local_slope, _ = local_wire_geometry(image, rating_box, 1000, local_slope, search_above=True)
                symbol = [max(0, rating_box[0]-round(label_h*2.3)), max(0,rating_box[1]-6),
                          min(1000,rating_box[2]+3), min(1000,rating_box[3]+4)]
        elif category in {'FUSE', 'LIGHT', 'PILOT LIGHT', 'INDICATOR'} and labels.get('phase_group_polygon'):
            xs, ys = zip(*labels['phase_group_polygon'])
            rating_box = [round(min(ys)*1000/height), round(min(xs)*1000/width),
                          round(max(ys)*1000/height), round(max(xs)*1000/width)]
            local_slope = caption_slope(rating_box)
            # One explicitly labelled source group, shared by the fuse and lamps.
            symbol = padded(rating_box, 22, 6)
            if circles:
                reference_box = list(symbol)
                first_x, _, first_r = circles[0]
                split = round((first_x-first_r-10)*1000/width)
                if rating_box[1] < split < rating_box[3]:
                    if category == 'FUSE':
                        rating_box = [rating_box[0],rating_box[1],rating_box[2],split]
                        symbol = [symbol[0],symbol[1],symbol[2],split]
                    else:
                        # The right-hand three circular glyphs and the colour captions.
                        end = round(max(x+r for x,_,r in circles)*1000/width)
                        rating_box = [rating_box[0],split,rating_box[2],min(1000,end+4)]
                        symbol = [max(0,rating_box[0]-2),split,
                                  min(1000,round(max(y+r for _,y,r in circles)*1000/height)+3),
                                  min(1000,end+4)]
        if not rating_box or not symbol:
            continue
        # For a literal printed, non-assembly device the electrical role can be
        # recorded locally. DOL internals still require contextual assessment.
        roles = {'MCB': 'Aptomat nhánh bảo vệ quá dòng', 'MCCB': 'Aptomat khối bảo vệ quá dòng',
                 'ACB': 'Máy cắt đầu nguồn', 'RCBO': 'Aptomat bảo vệ quá dòng và dòng rò',
                 'RCCB': 'Aptomat bảo vệ dòng rò', 'FUSE': 'Cầu chì bảo vệ mạch',
                 'LIGHT': 'Đèn chỉ thị pha nguồn', 'PILOT LIGHT': 'Đèn chỉ thị pha nguồn'}
        if category in roles and not row.get('technical_analysis'):
            details = [roles[category], row.get('spec'), f"Lộ {tag}" if tag else None,
                       row.get('connected_load')]
            row['technical_analysis'] = ' · '.join(str(v) for v in details if v) + '. Căn cứ nhãn nguồn cùng vị trí.'
        proposal = {'device_id': str(index), 'symbol_box_2d': symbol, 'text_box_2d': rating_box,
                    'geometry_source': 'ocr_schedule', 'tag_box_2d': tag_box}
        if reference_box:
            proposal['group_reference_box_2d'] = reference_box
        if tag_box:
            load_box = match_load(tag_box, row.get('connected_load'))
            if not row.get('connected_load') and load_column is not None:
                candidates = [box for text, box in entries if abs(box[1]-load_column)<35
                              and abs(center(box)-center(tag_box))<25 and re.search(r'[A-Z]{2,}',text)]
                if len(candidates)==1:
                    load_box = candidates[0]
                    row['connected_load'] = literal_text[tuple(load_box)]
            if load_box:
                proposal.update(load_box_2d=load_box, load_label=row['connected_load'],
                                relationship_evidence='Nhãn tải và mã lộ nằm cùng hàng trên bảng sơ đồ.')
        if image is not None:
            quads = {}
            for key in ('symbol_box_2d', 'text_box_2d', 'tag_box_2d', 'load_box_2d'):
                box = proposal.get(key)
                if not box:
                    continue
                points = polygons.get(tuple(box), box_points(box)) if key != 'symbol_box_2d' else box_points(box)
                quads[key] = enclosing_quad(points, local_slope, image_size, padding=4)
            proposal['crop_quads'] = quads
            proposal['symbol_box_2d'] = quad_box(quads['symbol_box_2d'])
            if tag_box and proposal.get('load_box_2d'):
                points = [point for quad in quads.values() for point in quad]
                proposal['branch_quad'] = enclosing_quad(points, local_slope, image_size, padding=3)
        replaced.add(str(index))
        proposals.append(proposal)
    if image is not None:
        # Every symbol on a shared feeder row belongs to the same continuous
        # source strip. A breaker-only strip must not bisect its DOL block.
        groups = {}
        for proposal in proposals:
            row = part['devices'][int(proposal['device_id'])]
            tag = plain(row.get('tag') or '').strip()
            if tag in by_tag and proposal.get('crop_quads'):
                groups.setdefault(tag, []).append(proposal)
        for group in groups.values():
            if not any(proposal.get('load_box_2d') for proposal in group):
                continue
            reference = next((p for p in group if not is_printed_dol(part['devices'][int(p['device_id'])])), group[0])
            (x1,y1),(x2,y2) = reference['crop_quads']['symbol_box_2d'][:2]
            row_slope = (y2-y1)/(x2-x1) if x2>x1 else 0.0
            points = [point for proposal in group for quad in proposal['crop_quads'].values() for point in quad]
            combined = enclosing_quad(points, row_slope, image_size, padding=3)
            for proposal in group:
                proposal['branch_quad'] = combined
    part['boxes'] = [b for b in part['boxes'] if str(b.get('device_id')) not in replaced] + proposals


def read_panel_text(image):
    """A single local OCR call over the same complete image used by vision."""
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    rows, _ = engine(np.asarray(image), use_cls=False)
    return rows or [], row_slope(image)


def ground_printed_branch_tags(parts, text_rows, slope, image_size):
    """Bind a unique printed tag to its literal load in the same table row."""
    from app.services.ingestion.cad_source_evidence import plain
    from statistics import median

    width, height = image_size
    def load_key(value):
        key = re.sub(r'[^A-Z0-9]', '', plain(value or ''))
        return re.sub(r'O(?=\d+$)', '0', key)

    entries = []
    for polygon, text, confidence in text_rows:
        if float(confidence) < .6 or not polygon:
            continue
        x = sum(point[0] for point in polygon) / len(polygon) / width
        y = sum(point[1] for point in polygon) / len(polygon) / height
        entries.append((plain(text).strip(), x, y - (slope or 0) * x))
    tags = [(text, x, y) for text, x, y in entries if re.fullmatch(r'[A-Z]{1,3}\d{1,3}', text)]
    assignments = []
    tag_loads = {}
    for part in parts:
        for row in part['devices']:
            if row.get('tag') and row.get('connected_load'):
                tag_loads.setdefault(row['tag'], set()).add(load_key(row['connected_load']))
            if row.get('tag') or not row.get('connected_load'):
                continue
            load = load_key(row['connected_load'])
            labels = [(text, x, y) for text, x, y in entries if len(load) >= 6 and load_key(text) == load]
            if len(labels) != 1:
                continue
            text, x, y = labels[0]
            column = [(tag, tag_x, tag_y) for tag, tag_x, tag_y in tags if x - tag_x > .18]
            if len(column) < 2:
                continue
            center = median(tag_x for _, tag_x, _ in column)
            column = sorted([(tag, tag_y) for tag, tag_x, tag_y in column if abs(tag_x - center) < .018],
                            key=lambda item: item[1])
            gaps = [b[1] - a[1] for a, b in zip(column, column[1:]) if b[1] > a[1]]
            if not gaps:
                continue
            candidates = [tag for tag, tag_y in column if abs(y - tag_y) < min(.036, median(gaps) * .49)]
            if len(candidates) != 1:
                continue
            tag = candidates[0]
            tag_loads.setdefault(tag, set()).add(load)
            assignments.append((row, tag, text))
    for row, tag, text in assignments:
        if len(tag_loads[tag]) != 1:
            continue
        row['tag'] = tag
        row['location'] = row.get('location') or 'Lộ ' + tag
        observed = row.get('source_observations') or {}
        row['source_observations'] = {**observed, 'source_checks': [*(observed.get('source_checks') or []),
            {'field': 'tag', 'value': tag, 'observed_text': text, 'verification_status': 'ocr_same_row'}]}


def row_slope(image):
    """Project long, near-horizontal source wires into normalized coordinates."""
    import cv2
    import numpy as np
    canvas=image.copy();canvas.thumbnail((1600,1600))
    gray=cv2.cvtColor(np.asarray(canvas.convert('RGB')),cv2.COLOR_RGB2GRAY)
    lines=cv2.HoughLinesP(cv2.Canny(gray,50,150),1,np.pi/1800,60,
                          minLineLength=canvas.width*.4,maxLineGap=30)
    values=[]
    for x1,y1,x2,y2 in lines.reshape(-1,4) if lines is not None else []:
        if x1!=x2 and abs((y2-y1)/(x2-x1))<.15:
            values.append((y2-y1)/(x2-x1)*canvas.width/canvas.height)
    if len(values)<5 or np.quantile(values,.9)-np.quantile(values,.1)>.08:
        return None
    return float(np.median(values))


def owns_symbol(box, ownership, slope):
    if box and isinstance(ownership,dict):
        cy,cx=(box[0]+box[2])/2,(box[1]+box[3])/2
        upper,lower=ownership['upper'],ownership['lower']
        return upper[0]+upper[1]*(cx-250)<=cy<lower[0]+lower[1]*(cx-250)
    if not box or not ownership or slope is None:return True
    # Same circuit, common reference column: a supply at the load side can be
    # lower in the photo than its breaker. Raw y-only filtering loses that row.
    y=max(0,min(1000,(box[0]+box[2])/2-slope*((box[1]+box[3])/2-250)))
    return ownership[0]<=y<ownership[1] or ownership[1]==1000 and y==1000


def has_vertical_circuit_columns(image) -> bool:
    """Detect whether the panel schematic routes feeders vertically into columns."""
    import cv2
    import numpy as np

    canvas = image.copy()
    canvas.thumbnail((1600, 1600))
    w, h = canvas.size
    if w <= 0 or h <= 0:
        return False
    gray = cv2.cvtColor(np.asarray(canvas.convert('RGB')), cv2.COLOR_RGB2GRAY)
    lines = cv2.HoughLinesP(
        cv2.Canny(gray, 50, 150), 1, np.pi / 1800, 50,
        minLineLength=max(24, h * 0.11), maxLineGap=25,
    )
    if lines is None:
        return False
    vertical_xs = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        dy = abs(y2 - y1)
        dx = abs(x2 - x1)
        if dy == 0 or dx / dy > 0.12:
            continue
        x_mid = (x1 + x2) / 2.0 / w
        y_mid = (y1 + y2) / 2.0 / h
        # Ignore outer drawing border frames near left/right edges
        if 0.08 < x_mid < 0.92 and 0.12 < y_mid < 0.88:
            vertical_xs.append(x_mid)
    if len(vertical_xs) < 3:
        return False
    clusters = []
    for x in sorted(vertical_xs):
        if clusters and abs(x - clusters[-1][-1]) < 0.04:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    distinct = [sum(c) / len(c) for c in clusters]
    return bool(len(distinct) >= 3 and (max(distinct) - min(distinct)) >= 0.25)


def circuit_bands(image, slope):
    """Use source wire baselines for small reads; never sever vertical-column feeders."""
    import cv2
    import numpy as np
    if has_vertical_circuit_columns(image):
        return []
    canvas=image.copy();canvas.thumbnail((1600,1600));w,h=canvas.size
    gray=cv2.cvtColor(np.asarray(canvas.convert('RGB')),cv2.COLOR_RGB2GRAY)
    lines=cv2.HoughLinesP(cv2.Canny(gray,50,150),1,np.pi/1800,50,
                          minLineLength=w*.2,maxLineGap=50)
    observations=[]
    for x1,y1,x2,y2 in lines.reshape(-1,4) if lines is not None else []:
        if x1==x2 or abs((y2-y1)/(x2-x1))>.15:continue
        if min(x1,x2)>w*.45 or max(x1,x2)<w*.5:continue
        x=(x1+x2)/2/w*1000
        own_slope=(y2-y1)/(x2-x1)*w/h
        y=(y1+y2)/2/h*1000-own_slope*(x-250)
        if 0<y<1000:observations.append((float(y),float(own_slope)))
    groups=[]
    for observation in sorted(observations):
        if groups and observation[0]-float(np.median([r[0] for r in groups[-1]]))<12:groups[-1].append(observation)
        else:groups.append([observation])
    centers=[(float(np.median([r[0] for r in g])),float(np.median([r[1] for r in g]))) for g in groups]
    if not 6<=len(centers)<=24:return []
    edges=[(0,0)]+[((a[0]+b[0])/2,(a[1]+b[1])/2) for a,b in zip(centers,centers[1:])]+[(1000,0)]
    i=1
    while i<len(edges)-1:
        if edges[i][0]-edges[i-1][0]<30:edges.pop(i)
        else:i+=1
    bands=[{'box_2d':[max(0,min(a[0]-a[1]*250,a[0]+a[1]*750)-28),0,
                       min(1000,max(b[0]-b[1]*250,b[0]+b[1]*750)+28),1000],
             'ownership_y':{'upper':a,'lower':b}, 'wire_band':True,'rotation_degrees':0,
             'label':'Hàng dây nguồn '+str(i+1)} for i,(a,b) in enumerate(zip(edges,edges[1:]))]
    # Keep up to three complete neighbours in a bounded-height source crop.
    # This retains wire context without a separate remote request per row.
    result=[];index=0
    while index<len(bands):
        first=bands[index]
        end=index
        while end+1<min(index+3,len(bands)) and bands[end+1]['box_2d'][2]-first['box_2d'][0]<=220:
            end+=1
        last=bands[end]
        result.append({**first,'box_2d':[first['box_2d'][0],0,last['box_2d'][2],1000],
            'ownership_y':{'upper':first['ownership_y']['upper'],'lower':last['ownership_y']['lower']}})
        index=end+1
    return result


def crop_band(image, bounds, ownership, slope):
    """Keep the original pixel frame with connected overlap margin around neighbouring rows."""
    import numpy as np
    from PIL import Image
    left,top,right,bottom=bounds
    pixels=np.asarray(image.crop(bounds)).copy()
    if isinstance(ownership,dict):
        y=np.arange(top,bottom)[:,None]*1000/image.height
        x=np.arange(left,right)[None,:]*1000/image.width
        upper,lower=ownership['upper'],ownership['lower']
        pixels[(y<upper[0]+upper[1]*(x-250)-26)|(y>lower[0]+lower[1]*(x-250)+26)]=255
    elif ownership and slope is not None:
        y=np.arange(top,bottom)[:,None]*1000/image.height
        x=np.arange(left,right)[None,:]*1000/image.width
        projected=y-slope*(x-250)
        pixels[(projected<ownership[0]-26)|(projected>ownership[1]+26)]=255
    return Image.fromarray(pixels)


def shared_source_references(parts, references):
    from app.schemas.ai import ExtractedDeviceSchema
    from app.services.ingestion.cad_source_evidence import plain
    for reference in references:
        if not isinstance(reference,dict):continue
        text=str(reference.get('text') or '');spec=str(reference.get('spec') or '')
        label_ratios={re.sub(r'\s+','',v) for v in re.findall(r'\d+\s*/\s*\d+\s*V',plain(text))}
        spec_ratios={re.sub(r'\s+','',v) for v in re.findall(r'\d+\s*/\s*\d+\s*V',plain(spec))}
        if reference.get('category')!='POWER_SUPPLY' or not spec_ratios or not spec_ratios.issubset(label_ratios):
            continue
        try:
            header=ExtractedDeviceSchema.normalize_evidence_box(reference.get('box_2d'))
            group=ExtractedDeviceSchema.normalize_evidence_box(reference.get('applies_to_box_2d'))
        except (TypeError,ValueError,OverflowError):continue
        if not header or not group:continue
        for part in parts:
            by_id={str(b.get('device_id')):b for b in part['boxes']}
            for index,row in enumerate(part['devices']):
                kind=plain(' '.join(str(row.get(k) or '') for k in ('name','category')))
                if not re.search(r'BO (?:DOI )?NGUON|POWER.?SUPPLY',kind):continue
                box=by_id.get(str(index));symbol=(box or {}).get('symbol_box_2d')
                if not symbol:continue
                cy,cx=(symbol[0]+symbol[2])/2,(symbol[1]+symbol[3])/2
                if not (group[0]<=cy<=group[2] and group[1]<=cx<=group[3]):continue
                if not row.get('spec'):row['spec']=spec
                observed=row.get('source_observations') or {}
                row['source_observations']={**observed,'source_shared_label':reference}
                # The overview supplies a narrow common symbol column. Retain
                # its full width so a coarse locator cannot cut off one winding.
                box['symbol_box_2d']=[max(0,symbol[0]-8),max(0,group[1]-5),
                                      min(1000,symbol[2]+8),min(1000,group[3]+5)]
                box.update(text_box_2d=header,shared_label=True,group_reference_box_2d=group,
                    relationship_evidence=reference.get('relationship_evidence') or 'Đối chiếu tiêu đề nguồn với cột ký hiệu và dây nối chung trên ảnh gốc.')


def propose_branch_tags(parts):
    """Copy an explicitly read common circuit label, never synthesize a tag.

    Unique load identity only proposes the association. The exported tag and
    complete source wire context still go through independent pixel checking.
    """
    from app.services.ingestion.cad_source_evidence import plain
    branches={}
    for part in parts:
        boxes={str(b.get('device_id')):b for b in part['boxes']}
        for i,row in enumerate(part['devices']):
            box=boxes.get(str(i)) or {};load=re.sub(r'\W+','',plain(row.get('connected_load')))
            if load and row.get('tag') and box.get('tag_box_2d'):
                branches.setdefault(load,[]).append((row['tag'],box['tag_box_2d']))
    for part in parts:
        boxes={str(b.get('device_id')):b for b in part['boxes']}
        for i,row in enumerate(part['devices']):
            if row.get('tag') or row.get('category') not in {'CONTACTOR','POWER_SUPPLY','BỘ NGUỒN','BỘ ĐỔI NGUỒN'}:continue
            anchors=branches.get(re.sub(r'\W+','',plain(row.get('connected_load')))) or []
            if len({tag for tag,_ in anchors})!=1 or str(i) not in boxes:continue
            tag,box=anchors[0];row['tag']=tag
            row['location']=row.get('location') or 'Lộ '+tag
            boxes[str(i)]['tag_box_2d']=box
