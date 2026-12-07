"""Assembly accessory proposals derived strictly from drawing/AI evidence (never hardcoded templates)."""

SOURCES = [
    {'title': 'Schneider Electric – Star-delta assembly components',
     'url': 'https://www.se.com/uk/en/faqs/FA136856/'},
    {'title': 'ABB – Softstarter Handbook',
     'url': 'https://library.e.abb.com/public/6b4e1a3530814df0c12579bb0030e58b/1SFC132060M0201.pdf'},
    {'title': 'Schneider Electric – Altivar installation manual',
     'url': 'https://download.se.com/files?p_Doc_Ref=EAV64301&p_enDocType=User+guide'},
]


def propose_assembly_accessories(assembly_type, circuit, components, power_w=None, load=None, *, ai_proposals=None, completeness_gaps=None):
    """Return unconfirmed assembly proposals from AI analysis and detected functional completeness gaps (zero BOM hardcoding)."""
    known = {'DOL', 'STAR_DELTA', 'REVERSING', 'SOFT_STARTER', 'VFD', 'ATS', 'CAPACITOR_BANK', 'LIGHTING_CONTROL'}
    if assembly_type not in known:
        return []

    present_keys = {
        (str(c.get('category') or '').upper().strip(), str(c.get('name') or '').strip().lower())
        for c in (components or [])
        if isinstance(c, dict)
    }
    present_cats = {str(c.get('category') or '').upper().strip() for c in (components or []) if isinstance(c, dict)}

    context = []
    if load:
        context.append(str(load))
    if power_w is not None:
        context.append(f'Công suất phụ tải {power_w:g} W')
    for key, label in [('motor_rated_current_a', 'Dòng động cơ (A)'),
                       ('motor_voltage_v', 'Điện áp động cơ (V)'),
                       ('control_voltage_v', 'Điện áp điều khiển (V)')]:
        if isinstance(circuit, dict) and circuit.get(key) is not None:
            context.append(f'{label}: {circuit[key]}')

    result = []
    for item in (ai_proposals or []):
        if not isinstance(item, dict):
            continue
        cat = str(item.get('category') or '').upper().strip()
        name = str(item.get('name') or '').strip()
        if not name or (cat, name.lower()) in present_keys:
            continue
        result.append({
            'category': cat or 'ACCESSORY',
            'name': name,
            'spec': item.get('spec'),
            'quantity': item.get('quantity'),
            'unit': item.get('unit') or 'Cái',
            'quantity_basis': item.get('quantity_basis') or 'per_assembly',
            'basis': 'engineering_recommendation',
            'status': 'proposal',
            'included_in_total': False,
            'part_number': item.get('part_number'),
            'reason': item.get('reason') or 'Phát hiện từ ngữ cảnh sơ đồ / mạch điều khiển của cụm.',
            'condition': item.get('condition') or 'Chỉ bổ sung khi hồ sơ hoặc người dùng xác nhận tách riêng cho nhánh này.',
            'selection_note': item.get('selection_note') or 'Đối chiếu sơ đồ mạch điều khiển và danh mục vật tư chung của tủ trước khi chọn mã.',
            'input_context': context,
        })

    existing_proposal_cats = {r['category'] for r in result} | present_cats
    for gap_item in (completeness_gaps or []):
        if not isinstance(gap_item, dict):
            continue
        cat = str(gap_item.get('category') or '').upper().strip()
        name = str(gap_item.get('name') or '').strip()
        if not cat or not name or cat in existing_proposal_cats:
            continue
        existing_proposal_cats.add(cat)
        result.append({
            'category': cat,
            'name': name,
            'reason': gap_item.get('reason') or 'Thiếu phần tử điều khiển/bảo vệ theo đánh giá ngữ cảnh mạch.',
            'condition': gap_item.get('condition') or 'Chỉ bổ sung khi hồ sơ hoặc người dùng xác nhận.',
            'selection_note': gap_item.get('selection_note') or 'Chọn thông số theo mạch điều khiển thực tế.',
            'spec': gap_item.get('spec'),
            'quantity': gap_item.get('quantity'),
            'unit': gap_item.get('unit') or 'Cái',
            'quantity_basis': gap_item.get('quantity_basis') or 'per_assembly',
            'basis': 'completeness_review',
            'status': 'needs_confirmation',
            'included_in_total': False,
            'part_number': None,
            'input_context': context,
        })
    return result
