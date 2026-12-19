"""Per-circuit motor starter guidance (DOL, Star-Delta, Reversing, Soft Starter, VFD); functional proposals never become priced BOM rows."""
import re
import math
from app.services.ai.el_tools import plain


POWER_FACTORS = {'w': 1, 'kw': 1000, 'hp': 745.699872, 'cv': 735.49875}


def source_fields(device):
    source = device.get('source_observations')
    return source if isinstance(source, dict) else {}


def assembly_fields(source, *, allow_generic=True):
    fields = (source.get('motor_starter'), source.get('assembly') if allow_generic else None)
    assembly = next((value for value in fields if isinstance(value, dict) and value), None)
    if assembly is None:
        return {}
    return {**assembly, 'components': component_rows(assembly.get('components'))}


def component_rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def normalize_starter_observations(device):
    source = source_fields(device)
    observations = dict(source)
    raw_source = device.get('source_observations')
    if raw_source is not None and not isinstance(raw_source, dict):
        observations['raw_observations'] = raw_source
    for field in ('circuit', 'motor_starter', 'assembly'):
        value = source.get(field)
        if value is not None and not isinstance(value, dict):
            observations.update({f'raw_{field}': value, field: {}})
        elif field != 'circuit' and isinstance(value, dict) and 'components' in value:
            components = component_rows(value['components'])
            if components != value['components']:
                observations[field] = {**value, 'raw_components': value['components'], 'components': components}
    if device.get('circuit_context') is not None and not isinstance(device['circuit_context'], dict):
        observations['raw_circuit_context'] = device.pop('circuit_context')
    if observations != source:
        device['source_observations'] = observations


def circuit_fields(device):
    observed = source_fields(device).get('circuit')
    context = device.get('circuit_context')
    return {**(observed if isinstance(observed, dict) else {}),
            **(context if isinstance(context, dict) else {})}


def load_power_details(device):
    """Resolve explicit load power within this circuit, retaining its input unit."""
    circuit = circuit_fields(device)

    def record(value, unit, source):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return None
        try:
            number = float(str(value).replace(',', '.'))
        except ValueError:
            return None
        unit = str(unit).strip().lower()
        if not math.isfinite(number) or number <= 0 or unit not in POWER_FACTORS:
            return None
        return dict(value=number, unit=unit.upper() if unit != 'kw' else 'kW',
                    watts=number * POWER_FACTORS[unit], source=source)

    for scope, values in (('device', device), ('circuit', circuit)):
        original = record(values.get('power_value'), values.get('power_unit'), f'{scope}.power_value')
        if original:
            return original
        for field, unit in (('power_w', 'w'), ('motor_power_kw', 'kw'),
                            ('motor_power_hp', 'hp'), ('motor_power_cv', 'cv')):
            power = record(values.get(field), unit, f'{scope}.{field}')
            if power:
                return power
        power = record(values.get('power_value'), values.get('power_unit'), f'{scope}.power_value')
        if power:
            return power
    # Never inspect panel-wide notes or other circuits: their ratings may belong
    # to a different motor. Ambiguous alternatives require clarification.
    found = []
    for scope, values, fields in (
        ('circuit', circuit, ('connected_load', 'supply_location', 'motor_power', 'power')),
        ('device', device, ('connected_load', 'name', 'spec', 'observed_text')),
    ):
        for field in fields:
            text = str(values.get(field) or '')
            for match in re.finditer(r'(?<![\w.,/–−-])(\d+(?:[.,]\d+)?)\s*(kW|HP|CV|W)\b', text, re.I):
                # Do not turn a range (2–4 HP) into a single rated value.
                if re.search(r'\d\s*[-–/−]\s*$', text[:match.start()]):
                    return None
                power = record(match[1], match[2], f'{scope}.{field}')
                if power:
                    found.append(power)
    if not found:
        # Hỗ trợ nhận diện số công suất thuần không kèm đơn vị (ví dụ: 3000, 1500, 3.0)
        for scope, values in (('circuit', circuit), ('device', device)):
            for field in ('power', 'motor_power', 'power_w', 'p_w'):
                val = values.get(field)
                if val is not None and not isinstance(val, bool):
                    text = str(val).strip()
                    m = re.search(r'(?<![\w.,/–−-])(\d+(?:[.,]\d+)?)(?!\s*[A-Za-z0-9])', text)
                    if m:
                        try:
                            num = float(m.group(1).replace(',', '.'))
                            if num > 0:
                                unit = 'w' if num >= 100 else 'kw'
                                power = record(num, unit, f'{scope}.{field}_inferred')
                                if power:
                                    return power
                        except ValueError:
                            pass
        return None
    if any(abs(p['watts'] - found[0]['watts']) > max(1, found[0]['watts'] * .02) for p in found):
        return None
    return found[0]


def load_power_w(device):
    power = load_power_details(device)
    return power['watts'] if power else None


def _is_spare_device(device, upstream=None):
    """Return True when the device or its upstream feeder is marked spare/backup."""
    for item in (device, upstream):
        if not isinstance(item, dict):
            continue
        text = ' '.join(str(item.get(k) or '') for k in ('name', 'spec', 'connected_load', 'electrical_function', 'observed_text')).lower()
        if re.search(r'\b(?:bơm|bom|pump|động cơ|motor)\b', str(item.get('connected_load') or ''), re.I):
            continue
        if re.search(r'dự\s*phòng|du\s*phong|\bspare\b|\bbackup\b|\breserve\b', text, re.I):
            return True
        if str(item.get('tag') or '').strip().upper() in {'DP', 'SPARE'}:
            return True
    return False


def _norm_cat_group(category: str) -> str:
    cat = str(category or '').strip().upper()
    if cat in {'CB', 'MCB', 'MCCB', 'ACB', 'RCBO', 'RCCB'}:
        return 'BREAKER'
    if cat in {'LIGHT', 'INDICATOR', 'PILOT_LIGHT', 'LAMP'}:
        return 'INDICATOR'
    if cat in {'PUSH_BUTTON', 'PUSHBUTTON', 'BUTTON', 'PUSH_BUTTON_ON', 'PUSH_BUTTON_OFF'}:
        return 'PUSH_BUTTON'
    if cat in {'SELECTOR', 'SELECTOR_SWITCH', 'SWITCH'}:
        return 'SELECTOR'
    return cat


def _collect_category_brands(devices):
    """Find dominant explicit brand per device category and overall across the file."""
    from collections import Counter
    cat_counts = {}
    overall = Counter()
    ignored = {'', 'asian', 'asia', 'oem', '-', '---', 'chưa xác định', 'đang đối chiếu...', 'chọn hãng'}
    for d in devices:
        if not isinstance(d, dict):
            continue
        b = str(d.get('brand') or '').strip()
        if b.casefold() in ignored:
            continue
        grp = _norm_cat_group(d.get('category'))
        if grp:
            cat_counts.setdefault(grp, Counter())[b] += 1
        overall[b] += 1
        ms = assembly_fields(source_fields(d), allow_generic=False)
        for comp in (ms.get('components') or []):
            if not isinstance(comp, dict):
                continue
            cb = str(comp.get('brand') or '').strip()
            if cb.casefold() not in ignored:
                cgrp = _norm_cat_group(comp.get('category'))
                if cgrp:
                    cat_counts.setdefault(cgrp, Counter())[cb] += 1
    from app.core.config import settings
    cat_brand = {grp: cnt.most_common(1)[0][0] for grp, cnt in cat_counts.items() if cnt}
    default_brand = overall.most_common(1)[0][0] if overall else settings.DEFAULT_BRAND
    return cat_brand, default_brand


def starter_quotation_name(device):
    observations = source_fields(device)
    assembly = assembly_fields(observations, allow_generic=False)
    kind = assembly.get('type') or classify_motor_starter_type(' '.join(str(device.get(k) or '') for k in ('name', 'category', 'spec')))
    if not kind:
        name = device.get('name') or 'Thiết bị'
        if _is_spare_device(device) and 'dự phòng' not in name.lower():
            name += ' (Dự phòng)'
        return name
    name = {'DOL': 'Khởi động DOL', 'STAR_DELTA': 'Khởi động sao – tam giác',
            'REVERSING': 'Khởi động đảo chiều', 'SOFT_STARTER': 'Khởi động mềm', 'VFD': 'Biến tần'}.get(kind, device.get('name') or kind)
    power = load_power_details(device)
    if power:
        unit, value = power['unit'], power['value']
        if unit == 'W' and value >= 1000:
            value, unit = value / 1000, 'kW'
        name += f" {value:g}{unit}"
    if (_is_spare_device(device) or assembly.get('is_spare')) and 'dự phòng' not in name.lower():
        name += ' (Dự phòng)'
    return name


def classify_motor_starter_type(identity: str) -> str | None:
    if not identity:
        return None
    if re.search(r'\b(?:Y[-/]?\s*Δ|Y[-/]?\s*D|STAR[-_\s]*DELTA|SAO\s*[-–]?\s*TAM\s*GIÁC)\b', identity, re.I):
        return 'STAR_DELTA'
    if re.search(r'\b(?:REV|REVERSING|FWD[-_/]?REV|F/R|FORWARD[-_\s]*REVERSE|ĐẢO\s*CHIỀU)\b', identity, re.I):
        return 'REVERSING'
    if re.search(r'\b(?:SOFT[-_\s]*STARTER|KĐ\s*MỀM|KHỞI\s*ĐỘNG\s*MỀM|\bSS\b)\b', identity, re.I):
        return 'SOFT_STARTER'
    if re.search(r'\b(?:VFD|INV|INVERTER|BIẾN\s*TẦN|VVVF)\b', identity, re.I):
        return 'VFD'
    if re.search(r'\bD\.?O\.?L\.?\b|khởi động trực tiếp|direct.on.line', identity, re.I):
        return 'DOL'
    return None


def is_direct_starter_label(row):
    labels = (str(row.get(field) or '').strip() for field in ('observed_text', 'spec'))
    return bool(any(re.fullmatch(r'D\.?\s*O\.?\s*L\.?', label, re.I) for label in labels) or
                re.search(r'khởi động trực tiếp|direct.on.line', str(row.get('name') or ''), re.I))


def is_motor_starter_label(row):
    identity = ' '.join(str(row.get(k) or '') for k in ('observed_text', 'spec', 'name', 'category', 'electrical_function'))
    return bool(classify_motor_starter_type(identity))


def select_contactor_spec(current_a, voltage_v=None, power_w=None, poles=None):
    """Tính chọn dòng định mức contactor động lực AC-3 theo thông số tải thực tế (không tự gán điện áp cuộn hút)."""
    if not current_a and power_w and voltage_v:
        current_a = power_w / (math.sqrt(3) * voltage_v * 0.72) if voltage_v >= 380 else power_w / (voltage_v * 0.72)
    if not current_a:
        return None, None
    required_a = current_a * 1.25
    standards = [9, 12, 18, 22, 32, 40, 50, 65, 75, 85, 100, 125, 150, 185, 225, 300]
    chosen = next((std for std in standards if std >= required_a), None)
    if chosen is None:
        return None, None
    if poles is None and voltage_v:
        poles = 3 if voltage_v >= 380 else 1
    return (f"{poles}P " if poles else "") + f"{chosen}A", chosen


def select_tor_spec(current_a, power_w=None, voltage_v=None):
    """Tính chọn dải chỉnh định rơ le nhiệt bảo vệ quá tải."""
    if not current_a and power_w and voltage_v:
        current_a = power_w / (math.sqrt(3) * voltage_v * 0.72) if voltage_v >= 380 else power_w / (voltage_v * 0.72)
    if not current_a:
        return None, None
    ranges = [
        (0.63, 1.0), (1.0, 1.6), (1.6, 2.5), (2.5, 4.0), (4.0, 6.0),
        (5.0, 8.0), (6.0, 9.0), (7.0, 10.0), (9.0, 13.0), (12.0, 18.0),
        (16.0, 22.0), (18.0, 26.0), (24.0, 36.0), (28.0, 40.0),
        (34.0, 50.0), (45.0, 65.0), (54.0, 75.0), (63.0, 85.0), (70.0, 95.0)
    ]
    for low, high in ranges:
        if low <= current_a <= high:
            return f"Dải {low:g}-{high:g}A", f"{low:g}-{high:g}A"
    return f"Dải {current_a*0.8:.1f}-{current_a*1.2:.1f}A", f"{current_a:.1f}A"


def classify_assembly_type(identity: str) -> str | None:
    starter = classify_motor_starter_type(identity)
    if starter:
        return starter
    if re.search(r'\bATS\b|bộ chuyển nguồn|chuyển nguồn tự động', identity, re.I):
        return 'ATS'
    if re.search(r'tụ bù|bù công suất|\bAPFC\b|\bkVAr\b|capacitor\s*bank', identity, re.I):
        return 'CAPACITOR_BANK'
    if re.search(r'chiếu sáng.*(?:tự động|hẹn giờ|timer|contactor)|(?:hẹn giờ|timer).*chiếu sáng', identity, re.I):
        return 'LIGHTING_CONTROL'
    return None


def _strip_earth_conductor(cable_spec: str) -> str:
    """Remove trailing protective earth/ground conductor notation so (1x2.5)E is not mistaken for a 1P power cable."""
    if not cable_spec:
        return ''
    cleaned = re.sub(r'\+\s*\(?\s*(?:E|\d+\s*[x×]\s*[\d.,]+(?:\s*mm2?)?\s*E)\b[^+]*', '', cable_spec, flags=re.I)
    cleaned = re.sub(r'\(\s*E\s*\)\s*[\d.,]+', '', cleaned, flags=re.I)
    return cleaned.strip()


def _resolve_circuit_phase_and_voltage(device, upstream, circuit):
    """Analyze phase and motor/control voltage from upstream breaker, power cable, and load specs without blind hardcoding."""
    explicit_phase = str(circuit.get('phase') or '').strip().upper()
    explicit_mv = circuit.get('motor_voltage_v')
    spec_text = ' '.join(str(device.get(k) or '') for k in ('spec', 'observed_text', 'connected_load', 'name'))
    up_poles = upstream.get('poles') if isinstance(upstream, dict) else None
    up_spec = str(upstream.get('spec') or '') if isinstance(upstream, dict) else ''
    raw_cable = str(circuit.get('cable_spec') or circuit.get('cable') or device.get('cable_spec') or '')
    power_cable = _strip_earth_conductor(raw_cable)

    phase = None
    if explicit_phase in {'1P', '1 PHA', '1', '1P+N'}:
        phase = '1P'
    elif explicit_phase in {'3P', '3 PHA', '3', '3P+N'}:
        phase = '3P'
    if not phase:
        branch_phase = re.search(r'\b([13])\s*(?:P|pha)\b', spec_text, re.I)
        if branch_phase:
            phase = branch_phase[1] + 'P'

    # Upstream circuit breaker poles are stronger evidence than an unparsed cable string.
    if not phase and isinstance(up_poles, (int, float)) and not isinstance(up_poles, bool):
        phase = '3P' if up_poles >= 3 else '1P'
    if not phase and up_spec:
        if re.search(r'(?<!\w)[34]\s*P\b', up_spec, re.I):
            phase = '3P'
        elif re.search(r'(?<!\w)(?:1\s*P(?:\s*\+\s*N)?|2\s*P)\b', up_spec, re.I):
            phase = '1P'
    if not phase and power_cable:
        if re.search(r'\b(?:3|4)\s*[x×]\s*\d+', power_cable, re.I):
            phase = '3P'
        elif re.search(r'\b(?:1|2)\s*[x×]\s*\d+', power_cable, re.I):
            phase = '1P'
    if not phase:
        if re.search(r'\b1\s*P\b|220\s*V|230\s*V', spec_text, re.I):
            phase = '1P'
        elif re.search(r'\b3\s*P\b|380\s*V|400\s*V', spec_text, re.I):
            phase = '3P'

    if isinstance(explicit_mv, (int, float)) and not isinstance(explicit_mv, bool) and explicit_mv > 0:
        motor_voltage = explicit_mv
    else:
        voltage_label = re.search(r'\b(220|230|380|400|415)\s*V\b', spec_text, re.I)
        motor_voltage = int(voltage_label[1]) if voltage_label else {'1P': 220, '3P': 380}.get(phase)
    if not phase and motor_voltage:
        phase = '3P' if motor_voltage >= 300 else '1P'
    explicit_cv = circuit.get('control_voltage_v')
    control_voltage = explicit_cv if isinstance(explicit_cv, (int, float)) and not isinstance(explicit_cv, bool) and explicit_cv > 0 else None
    return phase, motor_voltage, control_voltage


def _lookup_catalog_match(category, spec, poles, in_a, brand, rows_cache):
    """Match component dynamically against published pricebook rows; never return hardcoded SKUs."""
    ignored_brands = {'', 'asian', 'asia', 'oem', '-', '---', 'chưa xác định', 'đang đối chiếu...', 'chọn hãng'}
    b_clean = str(brand or '').strip()
    if not rows_cache or b_clean.casefold() in ignored_brands or not (spec or poles or in_a):
        return '', None, []
    try:
        from app.services.ai.takeoff_pricebook import match_device
        res = match_device({
            'category': category,
            'spec': spec or '',
            'poles': poles,
            'in_a': in_a,
            'brand': b_clean,
        }, rows_cache, candidate_limit=3)
    except Exception:
        return '', None, []
    choices = res.get('candidates') or []
    if not choices:
        return '', None, []
    first = choices[0]
    if res.get('status') == 'matched' and (category != 'CONTACTOR' or
                                            re.search(r'\d\s*V(?:AC|DC)\b', str(spec or ''), re.I)):
        sku = first.get('sku') or ''
        return sku, first, choices
    return '', None, choices


PANEL_CONTROL_ROLES = {'CONTROL_PROTECTION', 'PHASE_RELAY', 'ALTERNATING_RELAY'}


def _control_roles(row):
    group = _norm_cat_group(row.get('category'))
    label = plain(' '.join(str(row.get(k) or '') for k in ('category', 'name', 'spec', 'tag')).replace('_', ' '))
    if group not in {'CONTROL_PROTECTION', 'BREAKER', 'FUSE', 'FUSE_HOLDER', 'SELECTOR', 'ALTERNATING_RELAY',
                     'PHASE_RELAY', 'TIMER', 'RELAY', 'PLC', 'CONTROLLER', 'INDICATOR', 'PUSH_BUTTON'}:
        if re.search(r'\b(?:nut nhan|nut an|push\s*button)\b', label):
            group = 'PUSH_BUTTON'
        elif re.search(r'\b(?:den bao|pilot\s*light|indicator)\b', label):
            group = 'INDICATOR'
        elif re.search(r'\b(?:mcb|mccb|aptomat)\b', label):
            group = 'BREAKER'
    if group == 'CONTROL_PROTECTION' or (
        group in {'BREAKER', 'FUSE', 'FUSE_HOLDER'} and re.search(r'dieu khien|control|\bdk\b', label)
    ):
        return {'CONTROL_PROTECTION'}
    if group == 'SELECTOR' and re.search(r'\b(?:ampe|volt|ammeter|voltmeter|as|vs)\b', label):
        return set()
    if group in {'ALTERNATING_RELAY', 'PHASE_RELAY', 'SELECTOR'}:
        return {group}
    if group in {'TIMER', 'RELAY', 'PLC', 'CONTROLLER'}:
        if re.search(r'luan phien|alternat', label):
            return {'ALTERNATING_RELAY'}
        if re.search(r'mat pha|nguoc pha|giam sat pha|phase (?:loss|sequence)', label):
            return {'PHASE_RELAY'}
        return {group}
    if group == 'INDICATOR':
        roles = set()
        if re.search(r'\b(?:on|run|chay|running)\b', label):
            roles.add('RUN')
        if re.search(r'\b(?:trip|fault|loi|su co|qua tai)\b', label):
            roles.add('TRIP')
        if not roles and str(row.get('quantity')).isdigit() and int(row['quantity']) >= 2:
            roles.update({'RUN', 'TRIP'})
        return roles
    if group == 'PUSH_BUTTON':
        roles = set()
        if re.search(r'\b(?:on|start|chay|khoi dong)\b', label):
            roles.add('START')
        if re.search(r'\b(?:off|stop|dung)\b', label):
            roles.add('STOP')
        if not roles and str(row.get('quantity')).isdigit() and int(row['quantity']) >= 2:
            roles.update(('START', 'STOP'))
        return roles
    return set()


def analyze_starter_control_evidence(device, upstream, panel_devices, circuit):
    """Collect genuine control evidence from drawing/AI analysis and sibling rows without hardcoded component rules."""
    scope = (device.get('source_file_id'), str(device.get('panel_code') or ''), device.get('source_page'))
    siblings = [
        d for d in (panel_devices or [])
        if d is not device and (d.get('source_file_id'), str(d.get('panel_code') or ''), d.get('source_page')) == scope
    ]
    observations = source_fields(device)
    existing_assembly = assembly_fields(observations)

    existing_panel_controls = []
    present = set()
    unassigned = []
    multiple_starters = any(_norm_cat_group(s.get('category')) not in {'BREAKER', 'CONTACTOR'}
                            and is_motor_starter_label(s) for s in siblings)
    for sib in siblings:
        grp = _norm_cat_group(sib.get('category'))
        roles = _control_roles(sib)
        if sib.get('connected_load') and plain(str(sib['connected_load'])) != plain(str(device.get('connected_load') or '')):
            roles &= PANEL_CONTROL_ROLES
        elif roles - PANEL_CONTROL_ROLES and not sib.get('connected_load') and multiple_starters:
            unassigned.append({'name': sib.get('name'), 'tag': sib.get('tag'), 'quantity': sib.get('quantity'),
                               'roles': sorted(roles - PANEL_CONTROL_ROLES)})
            roles &= PANEL_CONTROL_ROLES
        if roles:
            present.update(roles)
            existing_panel_controls.append({
                'category': sib.get('category'),
                'group': grp,
                'name': sib.get('name'),
                'quantity': sib.get('quantity'),
                'tag': sib.get('tag'),
            })

    # Collect explicit source/user components attached to this branch or device.
    source_controls = []
    for src in (existing_assembly.get('components') or []):
        if isinstance(src, dict) and (src.get('basis') in {'source', 'user_request'} or src.get('selection_source') == 'user_selected'):
            source_controls.append(dict(src))

    # Collect dynamic AI observations (from Vision/Text schematic analyzer) rather than hardcoded keyword rules.
    assessment = device.get('device_assessment') if isinstance(device.get('device_assessment'), dict) else {}
    raw_ai_items = component_rows(observations.get('ai_control_components')) or component_rows(assessment.get('assembly_components'))
    ai_components = []
    for part in source_controls:
        present.update(_control_roles(part))
    for item in raw_ai_items if isinstance(raw_ai_items, list) else []:
        if not isinstance(item, dict) or not item.get('name'):
            continue
        cat = str(item.get('category') or 'CONTROL').upper().strip()
        roles = _control_roles(item)
        if roles and roles <= present:
            continue
        present.update(roles)
        ai_components.append({
            'category': cat,
            'name': str(item.get('name')).strip(),
            'spec': item.get('spec') or None,
            'part_number': '',
            'sku': '',
            'quantity': item.get('quantity'),
            'unit': item.get('unit') or 'Cái',
            'use_in_quotation': False,
            'included_in_total': False,
            'brand': item.get('brand') or None,
            'requires_same_brand': False,
            'status': 'proposal',
            'basis': 'ai_observed',
            'reason': item.get('reason') or 'Quan sát trực tiếp từ phân tích AI trên sơ đồ/ghi chú nhánh.',
        })

    if source_controls:
        mode = 'source_explicit'
    elif ai_components:
        mode = 'ai_observed'
    elif existing_panel_controls:
        mode = 'panel_shared'
    else:
        mode = 'schematic_minimal'

    completeness_gaps = []
    if 'CONTROL_PROTECTION' not in present:
        completeness_gaps.append('CONTROL_PROTECTION')
    if not {'START', 'STOP'} <= present:
        completeness_gaps.append('CONTROL_ACTUATION')
    if not {'RUN', 'TRIP'} <= present:
        completeness_gaps.append('STATUS_ALARM_INDICATOR')

    return {
        'mode': mode,
        'present_roles': sorted(present),
        'existing_panel_controls': existing_panel_controls,
        'unassigned_panel_controls': unassigned,
        'ai_components': ai_components,
        'ai_summary': observations.get('ai_control_summary') or assessment.get('control_summary') or '',
        'completeness_gaps': completeness_gaps,
        'note': (
            'Thành phần điều khiển lấy theo dữ liệu nguồn/AI của chính sơ đồ; các chức năng điều khiển & cảnh báo còn thiếu được đưa vào danh mục cần xác nhận (không fix cứng vào báo giá).'
        ),
    }


def enrich_motor_starters(devices):
    from app.services.ai.assembly_accessories import propose_assembly_accessories, SOURCES
    from app.services.ai.assembly_accessory_selection import merge_proposal_choices
    from app.core.config import settings
    try:
        from app.services.ai.takeoff_pricebook import published_rows
        pricebook_rows = published_rows()
    except Exception:
        pricebook_rows = []
    for device in devices:
        if isinstance(device, dict):
            normalize_starter_observations(device)
    cat_brands, file_default_brand = _collect_category_brands(devices)
    def panel_key(row):
        return (row.get('source_file_id'), str(row.get('panel_code') or ''), row.get('source_page'))

    assigned_panel_controls = set()
    observed_panel_controls = set()
    for row in devices:
        if not isinstance(row, dict):
            continue
        source = source_fields(row)
        assembly = assembly_fields(source)
        saved = [part for part in assembly.get('components') or [] if isinstance(part, dict) and
                 (assembly.get('configuration_authoritative') or part.get('basis') in {'source', 'user_request'}
                  or part.get('selection_source') == 'user_selected')]
        assessment = row.get('device_assessment') or {}
        observed = component_rows(source.get('ai_control_components')) or (
            component_rows(assessment.get('assembly_components')) if isinstance(assessment, dict) else []
        )
        for part in [*saved, *observed]:
            if isinstance(part, dict):
                observed_panel_controls.update((panel_key(row), role) for role in _control_roles(part) & PANEL_CONTROL_ROLES)
    for device in devices:
        if not isinstance(device, dict) or source_fields(device).get('itemized_proposal'):
            continue
        identity = ' '.join(str(device.get(k) or '') for k in ('category', 'name', 'spec', 'electrical_function', 'observed_text'))
        observations = source_fields(device)
        existing_assembly = assembly_fields(observations)
        starter_type = classify_motor_starter_type(identity)
        assembly_type = starter_type or classify_assembly_type(identity) or existing_assembly.get('type')
        has_custom_assembly = bool(existing_assembly.get('components')) or device.get('record_kind') == 'assembly'
        if not has_custom_assembly and _norm_cat_group(device.get('category')) in {
            'BREAKER', 'MPCB', 'CONTACTOR', 'THERMAL_RELAY', 'OVERLOAD_PROTECTION', 'CONTROL_PROTECTION',
            'FUSE', 'INDICATOR', 'PUSH_BUTTON', 'SELECTOR', 'RELAY', 'TIMER', 'ALTERNATING_RELAY', 'PHASE_RELAY'
        }:
            continue
        if not assembly_type and not has_custom_assembly:
            continue
        if not assembly_type and has_custom_assembly:
            assembly_type = 'CUSTOM_ASSEMBLY'
        circuit = circuit_fields(device)
        power_input = load_power_details(device)
        power_w = power_input['watts'] if power_input else None
        reference = str(device.get('upstream_device') or '').strip()
        canonical = lambda value: re.sub(r'[^\w]', '', str(value or '')).casefold()
        matches = [d for d in devices if d is not device and reference and
                   str(d.get('category') or '').upper() in {'MCB', 'MCCB', 'MPCB', 'RCBO', 'RCCB', 'ACB'} and
                   canonical(reference) in {canonical(d.get('tag')), canonical(d.get('spec')),
                       canonical(str(d.get('category') or '')+' '+str(d.get('spec') or ''))} and
                   all(d.get(k) == device.get(k) for k in ('source_file_id', 'panel_code', 'source_page'))]
        upstream = matches[0] if len(matches) == 1 else None
        if not upstream and device.get('tag'):
            matches = [d for d in devices if d is not device and
                       str(d.get('category') or '').upper() in {'MCB', 'MCCB', 'MPCB', 'RCBO', 'RCCB', 'ACB'} and
                       canonical(d.get('tag')) == canonical(device['tag']) and
                       all(d.get(k) == device.get(k) for k in ('source_file_id', 'panel_code', 'source_page'))]
            upstream = matches[0] if len(matches) == 1 else None
        if not reference and not upstream and device.get('connected_load'):
            matches = [d for d in devices if d is not device and
                       str(d.get('category') or '').upper() in {'MCB', 'MCCB', 'MPCB', 'RCBO', 'RCCB', 'ACB'} and
                       canonical(d.get('connected_load')) == canonical(device['connected_load']) and
                       all(d.get(k) == device.get(k) for k in ('source_file_id', 'panel_code', 'source_page'))]
            upstream = matches[0] if len(matches) == 1 else None
        relationship_verified = bool(upstream and (device.get('evidence_region') or {}).get('load_verified') is True
                                     and (upstream.get('evidence_region') or {}).get('load_verified') is True)

        if upstream:
            for k, v in circuit_fields(upstream).items():
                if v and not circuit.get(k):
                    circuit[k] = v
            if not power_input:
                power_input = load_power_details(upstream)
                power_w = power_input['watts'] if power_input else None

        missing = []
        if not power_w:
            missing.append('Công suất động cơ (kW)')
        if not circuit.get('motor_rated_current_a'):
            missing.append('Dòng định mức động cơ (A)')
        if not circuit.get('motor_voltage_v'):
            missing.append('Điện áp động cơ (V)')
        if not circuit.get('control_voltage_v'):
            missing.append('Điện áp cuộn hút (V)')

        resolved_phase, motor_voltage, control_voltage = _resolve_circuit_phase_and_voltage(device, upstream, circuit)
        circuit['phase'] = resolved_phase
        circuit['motor_voltage_v'] = motor_voltage
        if control_voltage is not None:
            circuit['control_voltage_v'] = control_voltage

        motor_current = circuit.get('motor_rated_current_a')
        # Recompute inferred motor current if voltage changed (e.g., corrected from 220V to 380V on 3P circuits).
        if power_w and motor_voltage and not motor_current:
            if resolved_phase == '3P':
                motor_current = round(power_w / (math.sqrt(3) * motor_voltage * 0.85 * 0.85), 1)
            else:
                motor_current = round(power_w / (motor_voltage * 0.85 * 0.85), 1)
            circuit['motor_rated_current_a'] = motor_current

        if power_input and not device.get('spec'):
            device['spec'] = f"{power_input['value']:g}{power_input['unit']}" + (f" {motor_voltage:g}V" if motor_voltage else "")

        control_evidence = analyze_starter_control_evidence(device, upstream, devices, circuit)
        if control_evidence['unassigned_panel_controls']:
            missing.append('Đối chiếu số lượng và nhánh của các phần tử điều khiển đã tách riêng nhưng chưa ghi tải.')

        from app.core.config import settings
        brand = device.get('brand') or (upstream.get('brand') if upstream else None) or cat_brands.get('BREAKER') or cat_brands.get('CONTACTOR') or file_default_brand or settings.DEFAULT_BRAND
        control_brand = cat_brands.get('FUSE') or cat_brands.get('INDICATOR') or cat_brands.get('PUSH_BUTTON') or cat_brands.get('SELECTOR')
        if not control_brand:
            from app.services.ai.quotation_selection import _choose_shared_accessory_brand
            shared_acc_brand, _ = _choose_shared_accessory_brand(devices, pricebook_rows)
            control_brand = shared_acc_brand or brand
        control_supply = str(circuit.get('control_voltage_type') or '').upper()
        if control_supply not in {'AC', 'DC'}:
            voltage_text = ' '.join(str(device.get(k) or '') for k in ('spec', 'notes', 'observed_text'))
            mode = re.search(rf'\b{control_voltage:g}\s*V\s*(AC|DC)\b', voltage_text, re.I) if control_voltage else None
            control_supply = mode[1].upper() if mode else ''
        cv_suffix = f" {control_voltage:g}V{control_supply}" if control_voltage else ""

        def _match_comp_sku(comp_cat, comp_spec, comp_poles, comp_a, comp_brand):
            if comp_cat == 'CONTACTOR' and comp_spec and cv_suffix and 'V' not in comp_spec.upper():
                comp_spec += cv_suffix
            sku, choice, choices = _lookup_catalog_match(comp_cat, comp_spec, comp_poles, comp_a, comp_brand, pricebook_rows)
            return sku, choice, choices

        def _observed_control_components():
            # Append AI-observed controls first, then complete missing power+control circuit elements (non-hardcoded, zero panel duplication).
            items = []
            scope_key = panel_key(device)
            present = set(control_evidence['present_roles'])
            def missing_shared(role):
                key = (scope_key, role)
                return role not in present and key not in observed_panel_controls and key not in assigned_panel_controls
            for ctrl in control_evidence.get('ai_components') or []:
                c_copy = dict(ctrl)
                shared = _control_roles(ctrl) & PANEL_CONTROL_ROLES
                if shared and all((scope_key, role) in assigned_panel_controls for role in shared):
                    continue
                if shared:
                    assigned_panel_controls.update((scope_key, role) for role in shared)
                    c_copy['quantity_basis'] = 'per_panel'
                c_brand = c_copy.get('brand') or control_brand
                c_copy['brand'] = c_brand
                sku, choice, choices = _match_comp_sku(
                    c_copy.get('category'), c_copy.get('spec'), None, c_copy.get('in_a'), c_brand,
                )
                c_copy['part_number'] = sku
                c_copy['sku'] = sku
                c_copy['use_in_quotation'] = True
                c_copy['included_in_total'] = True
                if choice:
                    c_copy['selected_product'] = choice
                if choices:
                    c_copy['catalog_candidates'] = {c_brand: choices}
                items.append(c_copy)

            if is_spare_early or assembly_type in {'CUSTOM_ASSEMBLY', 'CAPACITOR_BANK', 'ATS', 'LIGHTING_CONTROL'}:
                return items

            # Leave ambiguous standalone controls in the panel inventory pending branch assignment.
            present.update(role for part in control_evidence['unassigned_panel_controls'] for role in part['roles'])
            context_text = ' '.join([
                identity,
                str(device.get('connected_load') or ''),
                str(device.get('notes') or ''),
                str(circuit.get('control_scheme') or ''),
                str(circuit.get('interlock') or ''),
                str(control_evidence.get('ai_summary') or ''),
            ]).lower()
            has_auto_or_remote = bool(re.search(
                r'chuyển\s+mạch|selector|man[\s/-]*off[\s/-]*auto|tay\s*[-/]\s*(?:0\s*[-/]\s*)?tự\s+động|'
                r'\bauto\b|tự\s+động|luân\s+phiên|phao|mức\s+nước|cảm\s+biến|\bbms\b|liên\s+động|chạy\s+từ\s+xa',
                context_text,
            ))
            is_alternating = bool(re.search(r'luân\s*phiên|alternat', context_text))

            def _add_comp(cat, name, spec_val=None, qty=1, unit='Cái', comp_brand=None, reason=''):
                b_use = comp_brand or control_brand
                sku, choice, choices = _match_comp_sku(cat, spec_val, None, None, b_use)
                comp = {
                    'category': cat,
                    'name': name,
                    'spec': spec_val,
                    'part_number': sku,
                    'sku': sku,
                    'quantity': qty,
                    'unit': unit,
                    'use_in_quotation': True,
                    'included_in_total': True,
                    'brand': b_use,
                    'requires_same_brand': False,
                    'status': 'proposal',
                    'basis': 'circuit_completion',
                    'reason': reason,
                }
                if choice:
                    comp['selected_product'] = choice
                if choices:
                    comp['catalog_candidates'] = {b_use: choices}
                if cat in PANEL_CONTROL_ROLES:
                    assigned_panel_controls.add((scope_key, cat))
                    comp['quantity_basis'] = 'per_panel'
                items.append(comp)

            cv_label = cv_suffix.strip() or None
            if missing_shared('CONTROL_PROTECTION'):
                _add_comp(
                    'CONTROL_PROTECTION',
                    'Bảo vệ nguồn mạch điều khiển',
                    cv_label,
                    qty=1, unit='Cái', comp_brand=brand,
                    reason='Hoàn thiện bảo vệ nguồn cấp mạch điều khiển cho tủ (chưa tách dòng riêng trên sơ đồ).',
                )
            if 'START' not in present:
                if starter_type == 'REVERSING':
                    _add_comp('PUSH_BUTTON_ON', 'Nút nhấn ON Thuận', None, 1, 'Cái', control_brand,
                              'Hoàn thiện nút nhấn chạy thuận cho mạch đảo chiều.')
                    _add_comp('PUSH_BUTTON_ON', 'Nút nhấn ON Nghịch', None, 1, 'Cái', control_brand,
                              'Hoàn thiện nút nhấn chạy nghịch cho mạch đảo chiều.')
                else:
                    _add_comp('PUSH_BUTTON_ON', 'Nút nhấn ON (Chạy)', None, 1, 'Cái', control_brand,
                              'Hoàn thiện nút nhấn khởi động để vận hành được mạch điều khiển.')
            if 'STOP' not in present:
                _add_comp('PUSH_BUTTON_OFF', 'Nút nhấn OFF (Dừng)', None, 1, 'Cái', control_brand,
                          'Hoàn thiện nút nhấn dừng để vận hành an toàn mạch điều khiển.')
            if has_auto_or_remote and 'SELECTOR' not in present:
                _add_comp('SELECTOR', 'Công tắc chuyển mạch Tay - 0 - Tự động', None, 1, 'Cái', control_brand,
                          'Mạch có chế độ tự động/tín hiệu ngoài nên cần chuyển mạch chọn chế độ.')
            if has_auto_or_remote and 'RELAY' not in present:
                _add_comp('RELAY', 'Rơ le trung gian (kèm đế)', cv_label, 1, 'Bộ', brand,
                          'Liên động / cách ly tín hiệu điều khiển tự động (phao, cảm biến, BMS).')
            if is_alternating and missing_shared('ALTERNATING_RELAY'):
                _add_comp('ALTERNATING_RELAY', 'Rơ le luân phiên bơm', cv_label, 1, 'Cái', brand,
                          'Đổi bơm ưu tiên theo chu kỳ vận hành.')
            if is_alternating and resolved_phase == '3P' and missing_shared('PHASE_RELAY'):
                _add_comp('PHASE_RELAY', 'Rơ le bảo vệ mất pha / ngược pha', f'3P {motor_voltage:g}VAC', 1, 'Cái', brand,
                          'Bảo vệ động cơ bơm 3 pha khi mất pha hoặc đảo thứ tự pha.')
            if 'RUN' not in present:
                _add_comp('INDICATOR', 'Đèn báo chạy (ON)', cv_label, 1, 'Cái', control_brand,
                          'Hiển thị trạng thái đang vận hành của nhánh khởi động.')
            if 'TRIP' not in present:
                _add_comp('INDICATOR', 'Đèn báo sự cố quá tải (TRIP)', cv_label, 1, 'Cái', control_brand,
                          'Cảnh báo sự cố quá tải / trip bảo vệ cho người vận hành.')
            return items

        is_spare_early = _is_spare_device(device, upstream)

        poles_count = {'3P': 3, '1P': 1}.get(resolved_phase)
        power_label = f"{power_input['value']:g}{power_input['unit']}" if power_input else ''

        if starter_type == 'STAR_DELTA':
            km_main_spec, km_main_a = select_contactor_spec(motor_current * 0.58 if motor_current else None, motor_voltage, power_w, poles_count)
            km_star_spec, km_star_a = select_contactor_spec(motor_current * 0.33 if motor_current else None, motor_voltage, power_w, poles_count)
            tor_spec_full, tor_range = select_tor_spec(motor_current * 0.58 if motor_current else None, power_w, motor_voltage)
            km_main_sku, _, km_main_choices = _match_comp_sku('CONTACTOR', km_main_spec, poles_count, km_main_a, brand)
            km_star_sku, _, km_star_choices = _match_comp_sku('CONTACTOR', km_star_spec, poles_count, km_star_a, brand)
            tor_sku, _, tor_choices = _match_comp_sku('THERMAL_RELAY', tor_spec_full, None, round(motor_current * 0.58, 1) if motor_current else None, brand)
            timer_sku, _, timer_choices = _match_comp_sku('TIMER', f'Sao-Tam giác{cv_suffix}'.strip(), None, None, brand)
            components = [
                {'category': 'CONTACTOR', 'name': f'Contactor chính {poles_count}P {km_main_a}A (KM-Main)' if km_main_a and poles_count else 'Contactor chính (KM-Main)', 'spec': km_main_spec,
                 'part_number': km_main_sku, 'sku': km_main_sku, 'catalog_candidates': {brand: km_main_choices} if km_main_choices else None,
                 'quantity': 1, 'unit': 'Cái', 'in_a': km_main_a, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Đóng cắt nguồn chính (0.58×Iđm ≈ {round(motor_current * 0.58, 1)}A).' if motor_current else 'Chưa có công suất động cơ để chọn dòng contactor.'},
                {'category': 'CONTACTOR', 'name': f'Contactor tam giác {poles_count}P {km_main_a}A (KM-Delta)' if km_main_a and poles_count else 'Contactor tam giác (KM-Delta)', 'spec': km_main_spec,
                 'part_number': km_main_sku, 'sku': km_main_sku, 'catalog_candidates': {brand: km_main_choices} if km_main_choices else None,
                 'quantity': 1, 'unit': 'Cái', 'in_a': km_main_a, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Đóng mạch chạy chế độ tam giác.'},
                {'category': 'CONTACTOR', 'name': f'Contactor sao {poles_count}P {km_star_a}A (KM-Star)' if km_star_a and poles_count else 'Contactor sao (KM-Star)', 'spec': km_star_spec,
                 'part_number': km_star_sku, 'sku': km_star_sku, 'catalog_candidates': {brand: km_star_choices} if km_star_choices else None,
                 'quantity': 1, 'unit': 'Cái', 'in_a': km_star_a, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Đóng điểm sao khởi động ban đầu (0.33×Iđm ≈ {round(motor_current * 0.33, 1)}A).' if motor_current else 'Chưa có công suất động cơ để chọn dòng contactor.'},
                {'category': 'OVERLOAD_PROTECTION', 'name': f'Rơ le nhiệt {tor_range}' if tor_range else 'Rơ le nhiệt', 'spec': tor_spec_full,
                 'part_number': tor_sku, 'sku': tor_sku, 'catalog_candidates': {brand: tor_choices} if tor_choices else None,
                 'quantity': 1, 'unit': 'Cái',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Bảo vệ quá tải nhiệt động cơ (gắn sau contactor chính, cùng hãng).'},
                {'category': 'TIMER', 'name': 'Rơ le thời gian Sao - Tam giác', 'spec': f'Sao - Tam giác{cv_suffix}'.strip(),
                 'part_number': timer_sku, 'sku': timer_sku, 'catalog_candidates': {brand: timer_choices} if timer_choices else None,
                 'quantity': 1, 'unit': 'Cái',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': False, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Chuyển mạch từ cấp sao sang tam giác.'},
                *_observed_control_components(),
            ]
        elif starter_type == 'REVERSING':
            km_spec, km_a = select_contactor_spec(motor_current, motor_voltage, power_w, poles_count)
            tor_spec_full, tor_range = select_tor_spec(motor_current, power_w, motor_voltage)
            km_sku, _, km_choices = _match_comp_sku('CONTACTOR', km_spec, poles_count, km_a, brand)
            tor_sku, _, tor_choices = _match_comp_sku('THERMAL_RELAY', tor_spec_full, None, motor_current, brand)
            components = [
                {'category': 'CONTACTOR', 'name': f'Contactor quay thuận {poles_count}P {km_a}A (KM-Forward)' if km_a and poles_count else 'Contactor quay thuận (KM-Forward)', 'spec': f'{km_spec}{cv_suffix}' if km_spec else None,
                 'part_number': km_sku, 'sku': km_sku, 'catalog_candidates': {brand: km_choices} if km_choices else None,
                 'quantity': 1, 'unit': 'Cái', 'in_a': km_a, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Đóng mạch quay chiều thuận (Iđm ~{motor_current}A).' if motor_current else 'Chưa có công suất động cơ để chọn dòng contactor.'},
                {'category': 'CONTACTOR', 'name': f'Contactor quay nghịch {poles_count}P {km_a}A (KM-Reverse)' if km_a and poles_count else 'Contactor quay nghịch (KM-Reverse)', 'spec': f'{km_spec}{cv_suffix}' if km_spec else None,
                 'part_number': km_sku, 'sku': km_sku, 'catalog_candidates': {brand: km_choices} if km_choices else None,
                 'quantity': 1, 'unit': 'Cái', 'in_a': km_a, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Đóng mạch quay chiều nghịch (khóa chéo liên động cơ/điện).'},
                {'category': 'OVERLOAD_PROTECTION', 'name': f'Rơ le nhiệt {tor_range}' if tor_range else 'Rơ le nhiệt', 'spec': tor_spec_full,
                 'part_number': tor_sku, 'sku': tor_sku, 'catalog_candidates': {brand: tor_choices} if tor_choices else None,
                 'quantity': 1, 'unit': 'Cái',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Bảo vệ quá tải nhiệt động cơ (chỉnh định tại ~{motor_current}A, cùng hãng contactor).' if motor_current else 'Chưa có công suất động cơ để chọn dải rơ le nhiệt.'},
                *_observed_control_components(),
            ]
        elif starter_type == 'SOFT_STARTER':
            ss_spec = f'{poles_count}P {power_label} {motor_voltage}V (~{motor_current}A)' if (power_label and motor_current and motor_voltage) else None
            ss_sku, _, ss_choices = _match_comp_sku('SOFT_STARTER', ss_spec, poles_count, motor_current, brand)
            components = [
                {'category': 'SOFT_STARTER', 'name': f'Bộ khởi động mềm {power_label}' if power_label else 'Bộ khởi động mềm',
                 'spec': ss_spec,
                 'part_number': ss_sku, 'sku': ss_sku, 'catalog_candidates': {brand: ss_choices} if ss_choices else None,
                 'quantity': 1, 'unit': 'Bộ', 'in_a': motor_current, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Điều khiển khởi động êm giảm dòng mở máy cho tải {power_label} ({motor_voltage}V).' if power_label and motor_voltage else 'Cần chốt thông số động cơ để chọn bộ khởi động mềm.'},
                *_observed_control_components(),
            ]
        elif starter_type == 'VFD':
            vfd_spec = f'{poles_count}P {power_label} {motor_voltage}V (~{motor_current}A)' if (power_label and motor_current and motor_voltage) else None
            vfd_sku, _, vfd_choices = _match_comp_sku('VFD', vfd_spec, poles_count, motor_current, brand)
            components = [
                {'category': 'VFD', 'name': f'Biến tần {power_label}' if power_label else 'Biến tần',
                 'spec': vfd_spec,
                 'part_number': vfd_sku, 'sku': vfd_sku, 'catalog_candidates': {brand: vfd_choices} if vfd_choices else None,
                 'quantity': 1, 'unit': 'Bộ', 'in_a': motor_current, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Điều khiển tốc độ vô cấp và bảo vệ động cơ {power_label} ({motor_voltage}V).' if power_label and motor_voltage else 'Cần chốt thông số động cơ để chọn biến tần.'},
                *_observed_control_components(),
            ]
        elif assembly_type == 'ATS':
            ats_amps = device.get('in_a') or motor_current
            ats_poles = device.get('poles')
            if not ats_poles and not ats_amps:
                missing.append('Số cực và dòng định mức ATS (P / A)')
            ats_spec = device.get('spec') or (' '.join(p for p in (f'{ats_poles}P' if ats_poles else '', f'{ats_amps:g}A' if ats_amps else '') if p) or None)
            ats_name_parts = ['Bộ chuyển nguồn tự động ATS', f'{ats_poles}P' if ats_poles else '', f'{ats_amps:g}A' if ats_amps else '']
            ats_name = ' '.join(p for p in ats_name_parts if p)
            ats_sku, _, ats_choices = _match_comp_sku('ATS', ats_spec, ats_poles, ats_amps, brand)
            components = [
                {'category': 'ATS', 'name': ats_name, 'spec': ats_spec,
                 'part_number': device.get('part_number') or ats_sku, 'sku': device.get('sku') or ats_sku,
                 'catalog_candidates': {brand: ats_choices} if ats_choices else None,
                 'quantity': 1, 'unit': 'Bộ', 'in_a': ats_amps, 'poles': ats_poles,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Đóng cắt chuyển đổi tự động giữa nguồn lưới và nguồn dự phòng.'},
                *_observed_control_components(),
            ]
        elif assembly_type == 'CAPACITOR_BANK':
            kvar_match = re.search(r'(\d+(?:[.,]\d+)?)\s*kVAr', identity, re.I)
            kvar_val = kvar_match.group(1) if kvar_match else None
            if not kvar_val:
                missing.append('Dung lượng phản kháng tụ bù (kVAr)')
            components = [
                {'category': 'POWER_FACTOR_CONTROLLER', 'name': 'Bộ điều khiển tụ bù tự động (APFC)', 'spec': f'APFC {kvar_val}kVAr' if kvar_val else None,
                 'part_number': '', 'sku': '', 'quantity': 1, 'unit': 'Bộ',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Điều khiển đóng cắt các cấp tụ bù hệ số công suất ({kvar_val}kVAr).' if kvar_val else 'Điều khiển đóng cắt các cấp tụ bù (chưa rõ số cấp/dung lượng).'},
                {'category': 'CONTACTOR', 'name': 'Contactor đóng cắt tụ bù', 'spec': 'Chuyên dụng tụ bù' if kvar_val else None,
                 'part_number': '', 'sku': '', 'quantity': 1, 'unit': 'Cái',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Đóng cắt cấp tụ bù hạn chế dòng xung đóng.'},
                {'category': 'CAPACITOR', 'name': f'Tụ bù hạ thế {kvar_val}kVAr' if kvar_val else 'Tụ bù hạ thế', 'spec': f'{kvar_val}kVAr' if kvar_val else None,
                 'part_number': '', 'sku': '', 'quantity': 1, 'unit': 'Bộ',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Bù công suất phản kháng tổng {kvar_val}kVAr.' if kvar_val else 'Chưa ghi rõ dung lượng kVAr trên sơ đồ.'},
                *_observed_control_components(),
            ]
        elif assembly_type == 'LIGHTING_CONTROL':
            km_spec, km_a = select_contactor_spec(motor_current, motor_voltage, power_w, poles_count)
            km_full_spec = f"{km_spec}{cv_suffix}".strip() if km_spec else None
            km_sku, _, km_choices = _match_comp_sku('CONTACTOR', km_spec, poles_count, km_a, brand)
            components = [
                {'category': 'CONTACTOR', 'name': f'Contactor chiếu sáng {poles_count}P {km_a}A' if km_a and poles_count else 'Contactor chiếu sáng', 'spec': km_full_spec,
                 'part_number': km_sku, 'sku': km_sku, 'catalog_candidates': {brand: km_choices} if km_choices else None,
                 'quantity': 1, 'unit': 'Cái', 'in_a': km_a, 'poles': poles_count,
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': 'Đóng cắt mạch chiếu sáng tự động/từ xa.'},
            ]
            if re.search(r'\btimer\b|hẹn\s*giờ', identity, re.I):
                timer_sku, _, timer_choices = _match_comp_sku('TIMER', f'{cv_suffix}'.strip(), None, None, brand)
                components.append(
                    {'category': 'TIMER', 'name': 'Rơ le thời gian (Timer)', 'spec': f'{int(control_voltage)}VAC' if control_voltage else None,
                     'part_number': timer_sku, 'sku': timer_sku, 'catalog_candidates': {brand: timer_choices} if timer_choices else None,
                     'quantity': 1, 'unit': 'Cái',
                     'use_in_quotation': True, 'brand': brand, 'requires_same_brand': False, 'status': 'confirmed', 'basis': 'assembly_function',
                     'reason': 'Sơ đồ/tên mạch có ghi nhận timer hẹn giờ chiếu sáng.'}
                )
            components.extend(_observed_control_components())
        elif assembly_type == 'CUSTOM_ASSEMBLY':
            components = list(existing_assembly.get('components') or [])
        else: # DOL
            contactor_spec, contactor_a = select_contactor_spec(motor_current, motor_voltage, power_w, poles_count)
            tor_spec_full, tor_range = select_tor_spec(motor_current, power_w, motor_voltage)
            km_sku, _, km_choices = _match_comp_sku('CONTACTOR', contactor_spec, poles_count, contactor_a, brand)
            tor_sku, _, tor_choices = _match_comp_sku('THERMAL_RELAY', tor_spec_full, None, motor_current, brand)
            c_spec_short = contactor_spec if contactor_a else ''
            c_full_spec = f"{c_spec_short}{cv_suffix}".strip() if c_spec_short else contactor_spec

            components = [
                {'category': 'CONTACTOR', 'name': f'Contactor {c_spec_short}' if c_spec_short else 'Contactor',
                 'spec': c_full_spec,
                 'part_number': km_sku, 'sku': km_sku, 'catalog_candidates': {brand: km_choices} if km_choices else None,
                 'quantity': 1, 'unit': 'Cái',
                 'in_a': contactor_a, 'poles': poles_count, 'use_in_quotation': True,
                 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Contactor {c_spec_short} đóng cắt nguồn động lực cho tải (Iđm ~{motor_current}A)' if c_spec_short else 'Chưa có công suất động cơ để chọn dòng contactor.'},
                {'category': 'OVERLOAD_PROTECTION', 'name': f'Rơ le nhiệt {tor_range}' if tor_range else 'Rơ le nhiệt', 'spec': tor_spec_full,
                 'part_number': tor_sku, 'sku': tor_sku, 'catalog_candidates': {brand: tor_choices} if tor_choices else None,
                 'quantity': 1, 'unit': 'Cái',
                 'use_in_quotation': True, 'brand': brand, 'requires_same_brand': True, 'status': 'confirmed', 'basis': 'assembly_function',
                 'reason': f'Rơ le nhiệt bảo vệ quá tải động cơ (chỉnh định tại ~{motor_current}A)' if motor_current else 'Chưa có công suất động cơ để chọn dải rơ le nhiệt.'},
                *_observed_control_components(),
            ]

        # A DOL symbol may describe the same contactor/overload/breaker already itemized on its branch.
        if assembly_type == 'DOL':
            def power_role(part):
                cat = str(part.get('category') or '').upper()
                pname = plain(f"{cat} {part.get('name') or ''}")
                if cat in {'THERMAL_RELAY', 'OVERLOAD_PROTECTION', 'OVERLOAD_RELAY'} or re.search(r'\b(?:r[oơ]\s*le\s*nhiet|relay\s*nhiet|overload)\b', pname):
                    return 'OVERLOAD'
                if cat == 'CONTACTOR' or re.search(r'\b(?:contactor|khoi\s*dong\s*tu)\b', pname):
                    return 'CONTACTOR'
                if cat in {'MCB', 'MCCB', 'ACB', 'MPCB', 'RCBO', 'RCCB', 'BREAKER'} or re.search(r'\b(?:mccb|mcb|aptomat)\b', pname):
                    return 'BREAKER'
                return cat

            branch_load = str(device.get('connected_load') or '').casefold().strip()
            standalone = {power_role(row) for row in devices if row is not device and panel_key(row) == panel_key(device)
                          and branch_load and str(row.get('connected_load') or '').casefold().strip() == branch_load}
            if upstream:
                standalone.add('BREAKER')
            observed_power = {power_role(part) for part in components if part.get('basis') == 'ai_observed'}
            components = [part for part in components if power_role(part) not in {'CONTACTOR', 'OVERLOAD', 'BREAKER'} or
                          (power_role(part) not in standalone and
                           (part.get('basis') != 'assembly_function' or power_role(part) not in observed_power))]

        # Keep explicit per-assembly inputs when enrichment runs again.
        existing = [c for c in (existing_assembly.get('components') or []) if isinstance(c, dict) and (c.get('name') or c.get('category'))]
        authoritative = existing_assembly.get('configuration_authoritative') is True
        if authoritative or assembly_type == 'CUSTOM_ASSEMBLY':
            components = existing
        else:
            # Recompute generated rows on refresh, preserving deliberate edits and legacy selections.
            for saved in existing:
                if not (saved.get('basis') in {'source', 'user_request'} or saved.get('selection_source') == 'user_selected'
                        or saved.get('use_in_quotation') and not saved.get('basis')):
                    continue
                same_category = [i for i, part in enumerate(components) if part.get('category') == saved.get('category')]
                match = next((i for i in same_category if components[i].get('name') == saved.get('name')), None)
                if match is None and len(same_category) == 1 and not _control_roles(saved):
                    match = same_category[0]
                if match is None:
                    components.append(saved)
                else:
                    components[match] = {**components[match], **saved}
        resolved = []
        for part in components:
            selected = part.get('basis') in {'source', 'user_request'} or part.get('use_in_quotation') is True
            if is_spare_early and not authoritative and part.get('basis') not in {'source', 'user_request'} and part.get('selection_source') != 'user_selected':
                selected = False
            resolved.append({**part, 'brand': part.get('brand') or brand, 'unit': part.get('unit') or 'Cái',
                             'use_in_quotation': selected, 'included_in_total': selected})
        # Đồng bộ hãng bắt buộc cho cặp Contactor & Rơ le nhiệt, và đồng bộ hãng theo từng nhóm thiết bị (đèn, nút nhấn, chuyển mạch...) trong cùng file
        km_brand = next((c.get('brand') for c in resolved if str(c.get('category') or '').upper() == 'CONTACTOR' and c.get('brand')), None)
        for c in resolved:
            c_cat = str(c.get('category') or '').upper()
            c_grp = _norm_cat_group(c_cat)
            if km_brand and c_cat in {'OVERLOAD_PROTECTION', 'THERMAL_RELAY'}:
                c['brand'] = km_brand
                c['requires_same_brand'] = True
            elif c_grp in {'INDICATOR', 'PUSH_BUTTON', 'SELECTOR'} and c.get('selection_source') != 'user_selected':
                c['brand'] = control_brand
                c['requires_same_brand'] = True
            elif c_grp in {'RELAY', 'TIMER'} and cat_brands.get(c_grp) and c.get('selection_source') != 'user_selected':
                c['brand'] = cat_brands[c_grp]
                c['requires_same_brand'] = True
        is_spare = _is_spare_device(device, upstream)
        if is_spare:
            cur_name = str(device.get('name') or '').strip()
            if cur_name and 'dự phòng' not in cur_name.lower():
                device['name'] = f"{cur_name} (Dự phòng)"
            cur_fn = str(device.get('electrical_function') or '').strip()
            if cur_fn and 'dự phòng' not in cur_fn.lower():
                device['electrical_function'] = f"{cur_fn} (Dự phòng)"
            elif not cur_fn:
                device['electrical_function'] = 'Dự phòng'
        for index, component in enumerate(resolved):
            component.setdefault('component_key', f'{component.get("category")}:{component.get("name")}:{index}')
            if observations.get('printed_starter_label_only'):
                component['source_origin'] = 'dol_analysis'
                component['source_note'] = 'Đề xuất từ phân tích DOL; linh kiện và định mức nội bộ chưa được ghi trên sơ đồ một sợi.'

        selection_context = {key: circuit[key] for key in
            ('motor_rated_current_a', 'motor_voltage_v', 'control_voltage_v', 'phase')
            if circuit.get(key) not in (None, '')}
        if power_input:
            selection_context['power_input'] = power_input
        upstream_in_a = upstream.get('in_a') if isinstance(upstream, dict) else None
        upstream_spec = (upstream.get('spec') or upstream.get('name') or f"{upstream_in_a}A") if isinstance(upstream, dict) else None
        for component in resolved:
            component['selection_context'] = selection_context
            cat = str(component.get('category') or '').upper()
            requirements = []
            if cat in {'CONTACTOR', 'OVERLOAD_PROTECTION', 'THERMAL_RELAY', 'SOFT_STARTER', 'VFD'}:
                load_lbl = ''
                if power_input:
                    unit_str = str(power_input.get('unit') or '').strip()
                    load_lbl = f"{power_input['value']:g}kW" if unit_str.lower() == 'kw' else f"{power_input['value']:g}{unit_str}"
                current = circuit.get('motor_rated_current_a')
                in_a = component.get('in_a')
                mv = circuit.get('motor_voltage_v')
                cv = circuit.get('control_voltage_v')
                if cat == 'CONTACTOR':
                    parts = [p for p in (
                        f"Tải {load_lbl}" if load_lbl else "",
                        f"Iđm ~{current} A → {in_a} A AC-3" if (current and in_a) else (f"Iđm ~{current} A" if current else ""),
                        (f"{mv:g}V" if mv else "") + (f" / Cuộn hút {int(cv)}V" if cv else ""),
                    ) if p]
                    requirements.append(" · ".join(parts))
                elif cat in {'OVERLOAD_PROTECTION', 'THERMAL_RELAY'}:
                    parts = [p for p in (
                        f"Tải {load_lbl}" if load_lbl else "",
                        f"Chỉnh định ~{current}A" if current else "",
                        "Lắp dưới contactor",
                    ) if p]
                    requirements.append(" · ".join(parts))
                elif load_lbl:
                    requirements.append(f"Tải {load_lbl}" + (f" · {mv:g}V" if mv else ""))
            component['selection_requirements'] = requirements

        ai_proposals = observations.get('ai_accessory_proposals') or (
            device.get('device_assessment').get('accessory_proposals')
            if isinstance(device.get('device_assessment'), dict) else None
        )
        covered = set(control_evidence['present_roles'])
        for part in resolved:
            covered.update(_control_roles(part))
        shared_key = (panel_key(device), 'CONTROL_PROTECTION')
        if shared_key in assigned_panel_controls or shared_key in observed_panel_controls:
            covered.add('CONTROL_PROTECTION')
        unresolved = [gap for gap, required in (
            ('CONTROL_PROTECTION', {'CONTROL_PROTECTION'}), ('CONTROL_ACTUATION', {'START', 'STOP'}),
            ('STATUS_ALARM_INDICATOR', {'RUN', 'TRIP'})) if not required <= covered]
        proposals = propose_assembly_accessories(
            assembly_type, circuit, resolved, power_w,
            device.get('connected_load') or circuit.get('supply_location'),
            ai_proposals=ai_proposals,
            completeness_gaps=unresolved if starter_type and not authoritative else [],
        )
        proposals = merge_proposal_choices(proposals, existing_assembly.get('accessory_proposals'))
        assembly = {
            'configuration_authoritative': authoritative,
            'type': assembly_type, 'basis': 'assembly_function', 'status': 'needs_engineering_selection',
            'is_spare': is_spare,
            'load': device.get('connected_load') or circuit.get('supply_location'),
            'load_power_w': power_w, 'power_input': power_input, 'upstream_reference': reference or None,
            'upstream_status': ('verified' if relationship_verified else 'candidate') if upstream else 'needs_review',
            'upstream': {k: upstream.get(k) for k in ('tag', 'name', 'spec', 'in_a', 'poles', 'icu_ka')} if upstream else None,
            'missing_inputs': missing,
            'selection_note': 'Aptomat đầu nguồn là ràng buộc phối hợp bảo vệ; dòng aptomat không phải dòng định mức động cơ.',
            'pricing_basis': 'selected_components' if any(c.get('use_in_quotation') is True for c in resolved) else 'assembly_only',
            'control_analysis': control_evidence,
            'components': resolved,
            'accessory_proposals': proposals,
            'recommendation_sources': SOURCES,
        }
        if observations.get('printed_starter_label_only'):
            assembly['source_note'] = 'Sơ đồ chỉ thể hiện nhãn DOL; danh sách linh kiện và thông số dưới đây là kết quả phân tích, cần xác nhận trước khi chọn mã.'
        obs_key = 'motor_starter' if starter_type else 'assembly'
        device['source_observations'] = {**observations, obs_key: assembly}
    return devices


def expand_motor_starters_to_devices(devices):
    """Expand assemblies that have a device breakdown; preserve source-only schedule labels."""
    enrich_motor_starters(devices)
    section_titles = {
        'DOL': 'Khởi động DOL',
        'STAR_DELTA': 'Khởi động Sao - Tam giác',
        'REVERSING': 'Khởi động Đảo chiều',
        'SOFT_STARTER': 'Khởi động mềm',
        'VFD': 'Biến tần',
        'ATS': 'Chuyển nguồn ATS',
        'CAPACITOR_BANK': 'Tụ bù công suất',
        'LIGHTING_CONTROL': 'Điều khiển & Chiếu sáng',
    }
    panel_shared_cats = {'CONTROL_PROTECTION', 'ALTERNATING_RELAY', 'PHASE_RELAY'}
    expanded = []
    for device in devices:
        if not isinstance(device, dict):
            expanded.append(device)
            continue
        obs = source_fields(device)
        if obs.get('printed_starter_label_only'):
            # The table locates the assembly. Its proposed component list is
            # useful for design and quotation, but does not identify drawn devices.
            expanded.append(device)
            continue
        assembly = assembly_fields(obs)
        comps = assembly.get('components') or []
        if not comps:
            expanded.append(device)
            continue
        if assembly.get('is_spare') and not any(c.get('use_in_quotation') is True for c in comps):
            expanded.append(device)
            continue

        atype = assembly.get('type') or 'DOL'
        base_section = section_titles.get(atype, 'Điều khiển & Khởi động')
        tag = str(device.get('tag') or '').strip()
        branch_section = f"{base_section} - {tag}" if tag and atype in {'DOL', 'STAR_DELTA', 'REVERSING', 'SOFT_STARTER', 'VFD'} else base_section
        parent_qty = device.get('quantity') or 1
        try:
            parent_qty = float(parent_qty)
        except (TypeError, ValueError):
            parent_qty = 1.0

        active_comps = [c for c in comps if isinstance(c, dict) and (c.get('use_in_quotation') is True or not assembly.get('is_spare'))]
        if not active_comps:
            expanded.append(device)
            continue

        for comp in active_comps:
            comp_cat = str(comp.get('category') or 'EQUIPMENT').upper().strip()
            is_shared = comp_cat in panel_shared_cats
            per_qty = comp.get('quantity') or 1
            try:
                total_qty = float(per_qty) * parent_qty
            except (TypeError, ValueError):
                total_qty = parent_qty
            qty_out = int(total_qty) if total_qty.is_integer() else round(total_qty, 2)
            row = {
                'name': comp.get('name') or comp_cat,
                'device_type': comp.get('name') or comp_cat,
                'category': comp_cat,
                'spec': comp.get('spec') or '',
                'brand': comp.get('brand') or device.get('brand') or '',
                'part_number': comp.get('part_number') or comp.get('sku') or '',
                'sku': comp.get('sku') or comp.get('part_number') or '',
                'quantity': qty_out,
                'unit': comp.get('unit') or 'Cái',
                'in_a': comp.get('in_a'),
                'poles': comp.get('poles'),
                'tag': None if is_shared else (tag or None),
                'parent_tag': tag or None,
                'location': device.get('location') or (tag or None),
                'panel_code': device.get('panel_code'),
                'panel_name': device.get('panel_name'),
                'section': 'Điều khiển & Bảo vệ' if is_shared else branch_section,
                'connected_load': None if is_shared else device.get('connected_load'),
                'upstream_device': device.get('upstream_device') or assembly.get('upstream_reference'),
                'source_file_id': device.get('source_file_id'),
                'source_filename': device.get('source_filename'),
                'source_page': device.get('source_page'),
                'source_type': device.get('source_type'),
                'evidence': device.get('evidence'),
                'evidence_region': device.get('evidence_region'),
                'evidence_image': device.get('evidence_image'),
                'evidence_images': device.get('evidence_images'),
                'box_2d': device.get('box_2d'),
                'technical_analysis': comp.get('reason') or device.get('technical_analysis'),
                'catalog_candidates': comp.get('catalog_candidates') or {},
                'selected_product': comp.get('selected_product'),
                'selection_source': comp.get('selection_source'),
                'requires_same_brand': bool(comp.get('requires_same_brand')),
                'record_kind': 'equipment',
                'source_observations': {
                    'source_revision': obs.get('source_revision'),
                    'observed_text': obs.get('observed_text'),
                    **({'coverage_review': obs['coverage_review']} if obs.get('coverage_review') else {}),
                    **({'printed_breaker_issues': obs['printed_breaker_issues']} if obs.get('printed_breaker_issues') else {}),
                    **({'audit_observed': obs['audit_observed']} if 'audit_observed' in obs else {}),
                    'expanded_from': {
                        'type': atype,
                        'parent_name': device.get('name'),
                        'parent_tag': tag or None,
                        'basis': comp.get('basis'),
                    },
                },
            }
            expanded.append(row)
    # Sort expanded warehouse rows cleanly by panel and functional/category picking order.
    section_order = {
        'Đầu vào': 0,
        'Đo lường & Giám sát': 1,
        'Động lực': 2,
        'Điều khiển & Bảo vệ': 3,
        'Điều khiển & Cảnh báo': 4,
    }
    cat_order = {
        'ACB': 1, 'MCCB': 2, 'MCB': 3, 'CB': 4, 'RCBO': 5, 'RCCB': 6, 'MPCB': 7,
        'PHASE_RELAY': 10, 'PILOT_LIGHT': 11, 'FUSE': 12, 'FUSE_HOLDER': 13, 'CT': 14, 'AMMETER': 15, 'VOLTMETER': 16,
        'CONTACTOR': 20, 'OVERLOAD_PROTECTION': 21, 'THERMAL_RELAY': 22, 'SOFT_STARTER': 23, 'VFD': 24, 'TIMER': 25,
        'CONTROL_PROTECTION': 30, 'ALTERNATING_RELAY': 31, 'RELAY': 32, 'RELAY_BASE': 33,
        'SELECTOR': 40, 'SELECTOR_SWITCH': 40, 'PUSH_BUTTON_ON': 41, 'PUSH_BUTTON_OFF': 42, 'PUSH_BUTTON': 43,
        'INDICATOR': 50,
    }
    indexed = list(enumerate(expanded))
    indexed.sort(key=lambda pair: (
        str(pair[1].get('panel_code') or ''),
        section_order.get(str(pair[1].get('section') or ''), 25),
        cat_order.get(str(pair[1].get('category') or '').upper(), 60),
        pair[0],
    ))
    return [item for _, item in indexed]
