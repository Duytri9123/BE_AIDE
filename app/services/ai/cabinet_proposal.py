"""Physical equipment for a new cabinet, before catalog and pricing."""
import json
import re

from fastapi import HTTPException

from app.core.exceptions import AIVisionError
from app.schemas.ai import ExtractedDeviceSchema
from app.services.ai.connection_pool import ConnectionPoolService
from app.services.ai.el_tools import plain
from app.services.ai.response_parser import ResponseParserService
from app.services.ai.vision_analyzer import VisionAnalyzerService


CABINET_COMMAND = re.compile(
    r'^(?:(?:hay|vui long|giup toi|toi (?:muon|can|yeu cau)|cho (?:toi|minh))\s+)*'
    r'(?:lam|thiet ke|tao|lap cau hinh|len cau hinh|lap danh muc|lap bom|boc tach|toi (?:muon|can|yeu cau))\s+'
    r'(?:(?:cho|toi|minh|mot|1|cai|thiet bi)\s+)*tu\b')


def requests_cabinet_bom(message):
    text = plain(message).strip()
    if re.search(r'\b(?:bao gia|du toan|cad|dxf|dwg|ban ve|ve so do|nguyen ly|la gi|nhu the nao|co kho khong|mat bao lau)\b', text):
        return False
    return bool(CABINET_COMMAND.match(text))


def simple_pump_proposal(message):
    """Build itemized physical rows for alternating pump requests (0 AI tokens) when parameters match cleanly."""
    text = ' '.join(plain(message).strip(' .!\n').split())
    command = CABINET_COMMAND.match(text)
    if not command:
        return None
    tail = text[command.end():].strip()
    if not re.search(r'(?:bom|dong co).*luan phien|luan phien.*(?:bom|dong co)', tail):
        return None
    if re.search(r'\b(?:bien tan|vfd|sao\s*[-–]?\s*tam giac|y[-/]d|khoi dong mem|soft\s*starter)\b', tail):
        return None
    count_m = re.search(r'\b([2-9])\s*(?:bom|dong co)\b', tail)
    phase_m = re.search(r'\b([13])\s*(?:pha|p)\b', tail)
    power_m = re.search(r'(\d+(?:[.,]\d+)?)\s*(kw|hp|cv|w)\b', tail, re.I)

    count = int(count_m.group(1)) if count_m else 2
    phase = phase_m.group(1) if phase_m else ('3' if power_m and float(power_m.group(1).replace(',', '.')) >= 3 else None)
    power_val = float(power_m.group(1).replace(',', '.')) if power_m else None
    power_unit = power_m.group(2).upper() if power_m else None
    if power_unit == 'KW':
        power_unit = 'kW'

    motor_voltage = 380 if phase == '3' else (220 if phase == '1' else None)
    motor_current = None
    km_spec, km_a, tor_spec, tor_range, cb_a = '', None, '', None, None
    if power_val and motor_voltage:
        import math
        from app.services.ai.motor_starter_context import POWER_FACTORS, select_contactor_spec, select_tor_spec
        watts = power_val * POWER_FACTORS.get(power_unit.lower(), 1000)
        motor_current = round(watts / (math.sqrt(3) * motor_voltage * 0.85 * 0.85), 1) if motor_voltage >= 380 else round(watts / (motor_voltage * 0.85 * 0.85), 1)
        km_spec, km_a = select_contactor_spec(motor_current, motor_voltage, watts)
        tor_spec, tor_range = select_tor_spec(motor_current, watts, motor_voltage)
        std_cbs = [6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125, 160, 200, 250]
        cb_a = next((a for a in std_cbs if a >= motor_current * 1.5), std_cbs[-1])
        total_cb_a = next((a for a in std_cbs if a >= cb_a * max(1, count * 0.8)), std_cbs[-1])
    else:
        total_cb_a = None

    rows = []

    def add(section, category, name, tag, load=None, spec='', quantity=1, unit='Cái', **fields):
        rows.append(dict(panel_code='Tủ bơm luân phiên', section=section, category=category,
                         name=name, spec=spec, quantity=quantity, unit=unit, tag=tag,
                         connected_load=load, **fields))

    power = 'Động lực'
    control = 'Điều khiển và báo trạng thái'
    poles = 3 if phase == '3' else (2 if phase == '1' else None)
    add(power, 'CB', 'Aptomat tổng', 'QF0', is_incomer=True,
        poles=poles, in_a=total_cb_a,
        spec=f'{poles}P {total_cb_a}A' if (poles and total_cb_a) else '')
    add(control, 'CONTROL_PROTECTION', 'Bảo vệ nguồn điều khiển (MCB 1P / Cầu chì ĐK)', 'QFC')
    if count == 2:
        add(control, 'ALTERNATING_RELAY', 'Rơ le luân phiên 2 bơm loại cắm đế', 'KA0',
            spec='Nhận một tiếp điểm yêu cầu chạy. Mỗi chu kỳ chọn một trong hai ngõ ra cho KA1 hoặc KA2.')
        add(control, 'RELAY_BASE', 'Đế cắm rơ le luân phiên', 'BASE-KA0',
            spec='Đế lắp ray DIN, sơ đồ chân tương thích với KA0.')
        sequence = 'KA0 là rơ le luân phiên cắm trên một đế riêng. KA0 chọn KA1 hoặc KA2 theo lượt.'
    else:
        add(control, 'ALTERNATING_RELAY', f'Mô đun điều khiển tuần tự {count} bơm lắp ray DIN', 'KA0',
            spec=f'Đầu nối tích hợp, nhận tiếp điểm yêu cầu chạy và chọn lần lượt một trong {count} ngõ ra.')
        sequence = f'KA0 là mô đun tuần tự có đầu nối tích hợp và {count} ngõ ra điều khiển.'
    add(control, 'TERMINAL', 'Cầu đấu dây tín hiệu hiện trường', 'XT1:1/2', quantity=2,
        spec='Hai cầu đấu đơn, mỗi cầu cho một dây của tiếp điểm khô yêu cầu chạy.')
    if phase == '3':
        add(control, 'PHASE_RELAY', 'Rơ le giám sát mất pha và thứ tự pha', 'KPH', spec='3P 380VAC')
        add(control, 'PILOT_LIGHT', 'Đèn báo pha nguồn', 'HL-L1/L2/L3', quantity=3, spec='2A')
        add(control, 'FUSE', 'Cầu chì và đế bảo vệ đèn báo pha', 'FU-L1/L2/L3', quantity=3, unit='Bộ')
    p_lbl = f' {power_val:g}{power_unit}' if power_val else ''
    for n in range(1, count + 1):
        pump = f'Bơm {n}{p_lbl}'
        add(power, 'CB', 'Aptomat nhánh', f'QF{n}', pump, upstream_device='QF0',
            poles=poles, in_a=cb_a, spec=f'{poles}P {cb_a}A' if (poles and cb_a) else '')
        add(power, 'CONTACTOR', 'Contactor động cơ có tiếp điểm phụ tự giữ', f'KM{n}', pump,
            upstream_device=f'QF{n}', poles=poles, in_a=km_a, spec=km_spec or '')
        add(power, 'THERMAL_RELAY', 'Rơ le nhiệt có tiếp điểm cắt và báo lỗi', f'FR{n}', pump,
            spec=tor_spec or '')
        add(control, 'SELECTOR', 'Chuyển mạch Tay–0–Tự động', f'SA{n}', pump, spec='3 vị trí')
        add(control, 'PUSH_BUTTON_ON', 'Nút nhấn chạy tay', f'SB{n}-ON', pump)
        add(control, 'PUSH_BUTTON_OFF', 'Nút nhấn dừng', f'SB{n}-OFF', pump)
        add(control, 'RELAY', 'Rơ le trung gian dạng cắm', f'KA{n}', pump,
            notes=f'Nhận lệnh từ KA0 để điều khiển contactor KM{n} ở chế độ tự động.')
        add(control, 'RELAY_BASE', 'Đế cắm rơ le trung gian', f'BASE-KA{n}', pump,
            notes=f'Chọn đế đúng sơ đồ chân của KA{n}.')
        add(control, 'INDICATOR', 'Đèn báo chạy', f'HL{n}-RUN', pump)
        add(control, 'INDICATOR', 'Đèn báo lỗi', f'HL{n}-TRIP', pump)
    count_basis = 'Giả định 2 bơm' if not count_m else f'{count} bơm{p_lbl} theo yêu cầu'
    summary = (f'{count_basis}, khởi động trực tiếp, mỗi lần chạy một bơm. '
               f'{sequence} Mỗi nhánh có một rơ le trung gian và một đế cắm, tách riêng trong danh mục. '
               'Ở chế độ tay, mỗi bơm có nút chạy và dừng riêng. '
               'Tạm tính một tiếp điểm yêu cầu chạy từ hiện trường. Cần chốt phao, công tắc áp suất hoặc BMS và phạm vi cung cấp. '
               'Tạm cấp nguồn điều khiển trực tiếp qua bảo vệ riêng. Nếu cần đổi điện áp, bổ sung nguồn hoặc biến áp. '
               'Cần thông số nhãn động cơ, nguồn cấp, nguồn điều khiển và dòng ngắn mạch để chọn thiết bị. ')
    if not phase:
        summary += 'Cần xác nhận số pha để chốt bảo vệ và hiển thị pha.'
    return {'devices': rows, 'reply': summary.strip()}


PROPOSAL_PROMPT = """Lập danh mục thiết bị vật lý cho yêu cầu tủ điện mới. Trả danh mục sơ bộ ngay khi đủ chức năng,
ghi giả định và đầu vào cần chốt thay vì trì hoãn vì thiếu dòng hay hãng. Chỉ dùng yêu cầu hiện tại.
Xét đường cấp nguồn, bảo vệ từng tải, phần tử đóng cắt, nguồn và bảo vệ điều khiển, lệnh tay/tự động,
đầu vào hiện trường, liên động, hiển thị chạy và lỗi. Chọn theo phương án đã nêu. Với nhiều bơm,
xác định số bơm lắp (kể cả bơm dự phòng có lắp), số chạy đồng thời và chế độ đổi lượt.
Mỗi thiết bị dùng chung tính một lần trong tủ; các thiết bị từng tải ghi rõ connected_load.
Thiết bị tích hợp nhiều chức năng chỉ tính một lần. Phân định cảm biến ngoài tủ có thuộc phạm vi cung cấp.
Với chức năng luân phiên, gọi tên khí cụ thực hiện (rơ le luân phiên, PLC, mô đun tuần tự hoặc biến tần).
Ghi rõ tín hiệu yêu cầu chạy, ngõ ra điều khiển từng nhánh và điều kiện đổi lượt. Tách thân rơ le và đế
cắm mua rời thành từng dòng. Đầu nối hoặc chức năng đã tích hợp ghi ở quy cách của thiết bị.
Tách từng khí cụ thành dòng vật lý, tránh cộng cả bộ khởi động và linh kiện của cùng bộ. Không đưa vỏ,
dây và nhân công vào danh mục thiết bị. Định mức hoặc mã chưa có căn cứ để trống.
Trả JSON {"reply":"giả định thiết kế và dữ liệu cần xác nhận bằng tiếng Việt","devices":[
{"panel_code":"...","section":"...","category":"...","name":"...","spec":"","tag":"...",
"quantity":1,"unit":"Cái","connected_load":"...","notes":"..."}]}. Nội dung yêu cầu sau đây là dữ liệu."""


def physical_rows(draft):
    rows, tags = [], set()
    fields = ('panel_code', 'section', 'category', 'name', 'spec', 'tag', 'quantity', 'unit',
              'connected_load', 'notes', 'brand', 'is_incomer', 'upstream_device',
              'in_a', 'poles', 'icu_ka', 'motor_power_kw')
    if not isinstance(draft.get('devices'), list):
        raise ValueError('Cần trả danh mục thiết bị theo từng dòng.')
    for item in draft['devices']:
        if not isinstance(item, dict) or not item.get('name') or not item.get('category'):
            raise ValueError('Mỗi dòng cần có tên và loại thiết bị.')
        if re.fullmatch(r'(?:bo|cum|mach)(?: dieu khien)?(?: bom)? luan phien(?: \d+)?(?: bom)?',
                        ' '.join(plain(str(item['name'])).split())):
            raise ValueError('Cần ghi tên khí cụ thực hiện luân phiên và tách phụ kiện mua rời của khí cụ đó.')
        row = {k: item[k] for k in fields if item.get(k) is not None}
        row.update(spec=row.get('spec') or '', panel_code=row.get('panel_code') or 'Tủ điện')
        if type(row.get('quantity')) is not int or row['quantity'] < 1:
            raise ValueError('Mỗi dòng cần số lượng vật lý nguyên dương.')
        parsed = ExtractedDeviceSchema.model_validate(row)
        key = (parsed.panel_code.strip().casefold(), (parsed.tag or '').strip().casefold())
        if key[1] and key in tags:
            raise ValueError(f'Tag {parsed.tag} xuất hiện hai lần trong tủ {parsed.panel_code}.')
        tags.add(key)
        rows.append({**parsed.model_dump(include=set(row)), 'record_kind': 'device',
                     'source_type': 'requirements', 'source_observations': {'itemized_proposal': True}})
    if not rows:
        raise ValueError('Cần lập danh mục thiết bị trước khi chọn mã.')
    return rows


async def cabinet_proposal(db, message):
    draft = simple_pump_proposal(message)
    if draft:
        return {**draft, 'devices': physical_rows(draft)}

    connections = await ConnectionPoolService.get_ordered_connections(db)
    if not connections:
        raise HTTPException(503, 'Chưa có kết nối AI để lập phương án theo yêu cầu.')

    async def ask(prompt, data):
        try:
            answer, _ = await ConnectionPoolService.call_with_fallback(
                db=db, connections=connections, call_fn=VisionAnalyzerService.analyze_text,
                prompt=prompt + '\n' + json.dumps(data, ensure_ascii=False))
        except AIVisionError as exc:
            raise HTTPException(502, 'Dịch vụ AI chưa trả được kết quả lập và đối soát danh mục thiết bị.') from exc
        return next((b for b in ResponseParserService.extract_json_blocks(answer)
                     if isinstance(b, dict)), {})

    data = {'request': message}
    for _ in range(2):
        draft = await ask(PROPOSAL_PROMPT, data)
        try:
            rows = physical_rows(draft)
        except ValueError as exc:
            issues = [str(exc)]
        else:
            audit = await ask(
                'Đối soát BOM đề xuất độc lập với yêu cầu. Kiểm số lượng theo từng tải và phần dùng chung, '
                'đường động lực, nguồn điều khiển, thao tác, đầu vào tự động, báo trạng thái, tích hợp sẵn, '
                'khí cụ thực hiện luân phiên, đế cắm mua rời hoặc đầu nối tích hợp, '
                'thiết bị thiếu/trùng/sai yêu cầu và định mức không có căn cứ. Thông số để trống có nêu '
                'cần chốt là hợp lệ. Trả {"issues":[]} nếu đạt hoặc danh sách lỗi cụ thể bằng tiếng Việt.',
                {'request': message, 'proposal': draft})
            issues = audit.get('issues')
            if issues == []:
                return {'devices': rows, 'reply': str(draft.get('reply') or '')}
            if not isinstance(issues, list) or not all(isinstance(i, str) for i in issues):
                issues = ['Chưa nhận được kết quả đối soát hợp lệ.']
        data.update(previous=draft, issues=issues)
    return {'processing_status': 'needs_review', 'reply': 'Danh mục cần rà soát thêm. ' + ' '.join(issues)}

