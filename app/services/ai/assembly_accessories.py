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

    gap_catalog = {
        'CONTROL_PROTECTION': {
            'category': 'CONTROL_PROTECTION',
            'name': 'Thiết bị bảo vệ mạch điều khiển (MCB / Cầu chì ĐK)',
            'reason': 'Sơ đồ nhánh mới thể hiện phần động lực; chưa thấy phần tử bảo vệ riêng cho mạch điều khiển.',
            'condition': 'Chỉ bổ sung nếu tủ chưa dùng chung bảo vệ ĐK hoặc cần bảo vệ riêng cho nhánh này.',
            'selection_note': 'Chọn dòng định mức, số cực và điện áp theo tải cuộn hút / mạch điều khiển thực tế.',
        },
        'CONTROL_ACTUATION': {
            'category': 'CONTROL_ACTUATION',
            'name': 'Cơ cấu thao tác đóng/cắt (Nút nhấn ON/OFF hoặc Công tắc chuyển mạch)',
            'reason': 'Chưa ghi nhận nút nhấn hay công tắc chuyển mạch trên nhánh này hoặc ở dòng thiết bị riêng của tủ.',
            'condition': 'Xác nhận phương án vận hành thực tế (nút nhấn tại chỗ, chuyển mạch Tay-0-Tự động, hay điều khiển ngoài).',
            'selection_note': 'Không tự cố định mẫu công tắc/nút nhấn; chốt theo yêu cầu vận hành của tủ.',
        },
        'STATUS_ALARM_INDICATOR': {
            'category': 'STATUS_ALARM_INDICATOR',
            'name': 'Đèn báo trạng thái & cảnh báo sự cố (Chạy ON / Quá tải TRIP)',
            'reason': 'Chưa ghi nhận đèn báo chạy hoặc cảnh báo lỗi quá tải riêng cho nhánh khởi động này.',
            'condition': 'Bổ sung nếu mặt tủ cần hiển thị trạng thái vận hành và cảnh báo nhảy rơ le nhiệt.',
            'selection_note': 'Chọn điện áp đèn đúng theo điện áp mạch điều khiển thực tế.',
        },
    }
    existing_proposal_cats = {r['category'] for r in result} | present_cats
    for gap_key in (completeness_gaps or []):
        spec = gap_catalog.get(gap_key)
        if not spec or spec['category'] in existing_proposal_cats:
            continue
        result.append({
            **spec,
            'spec': None,
            'quantity': None,
            'unit': 'Bộ',
            'quantity_basis': 'per_assembly',
            'basis': 'completeness_review',
            'status': 'needs_confirmation',
            'included_in_total': False,
            'part_number': None,
            'input_context': context,
        })
    return result
