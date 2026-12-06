"""Utilities to separate and normalize Fuses and Pilot Lights in Takeoff."""
from copy import deepcopy
import re
from app.services.ai.standard_device_catalog import get_standard_candidates

def split_and_normalize_metering_pilot_lights(devices: list[dict]) -> list[dict]:
    """
    Tách biệt hoàn toàn Cầu chì bảo vệ (FUSE) và Đèn báo pha (PILOT_LIGHT / LIGHT):
    - Khi bóc tách hoặc AI gộp thành 1 dòng (ví dụ 'Bộ hiển thị đo lường và đèn báo pha (3x2A-250V Đ V X)'):
      BẮT BUỘC TÁCH THÀNH 2 DÒNG ĐỘC LẬP:
      1) Cầu chì hạ thế bảo vệ đèn báo pha (FUSE, 2A-250V, 3 Cái, section 'Đo lường & Giám sát')
      2) Đèn báo pha (PILOT_LIGHT / LIGHT, 220V/250V, 3 Cái, section 'Đo lường & Giám sát')
    - Đảm bảo đèn báo pha và cầu chì luôn có section là 'Đo lường & Giám sát', không bị None.
    - Gộp các đèn báo pha lẻ (Đỏ, Vàng, Xanh) thành 1 dòng bộ 3 đèn báo pha Đ-V-X cho gọn gàng và chuẩn báo giá.
    """
    res: list[dict] = []
    lamps_to_combine: dict[tuple, list[dict]] = {}
    existing_fuse_scopes = {
        (d.get('panel_code'), d.get('source_file_id'), d.get('source_page'))
        for d in devices
        if isinstance(d, dict) and str(d.get('category') or '').upper() in {'FUSE', 'FUSE_HOLDER'}
    }

    for d in devices:
        row = deepcopy(d)
        n = str(row.get('name') or '').lower()
        s = str(row.get('spec') or '').lower()
        c = str(row.get('category') or '').upper()
        obs = str(row.get('observed_text') or '').lower()
        scope = (row.get('panel_code'), row.get('source_file_id'), row.get('source_page'))

        # Nhận diện tổng quát dòng bị gộp giữa Cầu chì bảo vệ (FUSE) và Đèn báo pha (LIGHT / PILOT_LIGHT)
        combined_text = f"{n} {s} {obs}"
        if (row.get('source_observations') or {}).get('itemized_proposal'):
            res.append(row)
            continue
        if c in {'LIGHT', 'PILOT_LIGHT', 'INDICATOR'} and re.search(
            r'\b(?:run|on|trip|fault|chạy|lỗi|sự cố|quá tải|dừng)\b', combined_text, re.I
        ):
            res.append(row)
            continue
        explicit_fuse_word = any(k in combined_text for k in ('cầu chì', 'cau chi', 'fuse')) or bool(re.search(r'\bfu\d*\b', combined_text))
        multi_fuse_rating = bool(re.search(r'\b\d+\s*[x×]\s*\d+(?:[.,]\d+)?\s*a\b', combined_text))
        has_fuse = explicit_fuse_word or multi_fuse_rating
        has_light = any(k in combined_text for k in ('đèn', 'den', 'báo pha', 'bao pha', 'pilot', 'light', 'đ v x', 'd v x', 'r s t', 'r-s-t', 'r y b')) or c in {'LIGHT', 'PILOT_LIGHT'}
        is_merged = has_fuse and has_light and c not in {'FUSE', 'FUSE_HOLDER'}

        if is_merged:
            # Trích xuất thông số dòng, áp, số pha thực tế từ văn bản nguồn (không tự bịa số khi thiếu)
            amp_match = re.search(r'(\d+(?:\.\d+)?)\s*a\b', combined_text, re.IGNORECASE)
            amp_val = float(amp_match.group(1)) if amp_match else None

            volt_match = re.search(r'(\d+)\s*v\b', combined_text, re.IGNORECASE)
            volt_val = float(volt_match.group(1)) if volt_match else None

            phase_match = re.search(r'(\d+)\s*[x×]', combined_text, re.IGNORECASE)
            is_three_phase = bool(phase_match and int(phase_match.group(1)) == 3) or any(k in combined_text for k in ('đ v x', 'd v x', 'r s t', 'r-s-t', 'r y b', '3 pha', '3 đèn'))
            qty = int(phase_match.group(1)) if phase_match else (3 if is_three_phase else (row.get('quantity') or 1))

            amp_str = f"{int(amp_val) if amp_val.is_integer() else amp_val}A" if amp_val is not None else ''
            volt_str = f"{int(volt_val)}V" if volt_val is not None else ''
            fuse_spec = '-'.join(p for p in (amp_str, volt_str) if p)

            # 1. Dòng Cầu chì bảo vệ (chỉ tách thêm nếu cùng tủ chưa có dòng FUSE riêng)
            if scope not in existing_fuse_scopes:
                fuse_row = deepcopy(row)
                fuse_candidates = get_standard_candidates('FUSE', fuse_spec, 'Cầu chì hạ thế', 1 if fuse_spec else None, amp_val, None)
                fuse_row.update({
                    'name': f'Cầu chì bảo vệ mạch đo lường & đèn báo ({fuse_spec})' if fuse_spec else 'Cầu chì bảo vệ mạch đo lường & đèn báo',
                    'device_type': 'Cầu chì hạ thế',
                    'category': 'FUSE',
                    'spec': fuse_spec or None,
                    'observed_text': f"{qty}x{fuse_spec}" if fuse_spec else (row.get('observed_text') or 'Cầu chì'),
                    'in_a': amp_val,
                    'voltage_v': volt_val,
                    'quantity': qty,
                    'unit': 'Cái',
                    'tag': 'FU',
                    'section': 'Đo lường & Giám sát',
                    'technical_analysis': f'{qty:02d} Cầu chì {fuse_spec or ""} bảo vệ ngắn mạch và quá dòng cho nhánh đo lường/đèn báo.'.replace('  ', ' ')
                })
                if fuse_candidates and not fuse_row.get('catalog_candidates'):
                    fuse_row['catalog_candidates'] = fuse_candidates
                    existing_brand = fuse_row.get('brand')
                    if existing_brand and existing_brand in fuse_candidates:
                        fuse_row['suggested_sku'] = fuse_candidates[existing_brand][0].get('sku')
                res.append(fuse_row)
                existing_fuse_scopes.add(scope)

            # 2. Dòng Đèn báo pha
            light_row = deepcopy(row)
            light_candidates = get_standard_candidates('LIGHT', volt_str or '', 'Đèn báo pha', 1, None, None)
            light_row.update({
                'name': 'Đèn báo pha',
                'device_type': 'Đèn báo pha',
                'category': 'PILOT_LIGHT',
                'spec': volt_str or 'Đèn báo pha',
                'observed_text': 'Đèn báo pha',
                'in_a': None,
                'voltage_v': volt_val,
                'quantity': qty,
                'unit': 'Cái',
                'tag': 'HL',
                'section': 'Đo lường & Giám sát',
                'technical_analysis': f'{qty:02d} Đèn báo pha giám sát sự hiện diện điện áp các pha nguồn tổng.'
            })
            if light_candidates and not light_row.get('catalog_candidates'):
                light_row['catalog_candidates'] = light_candidates
                existing_brand = light_row.get('brand')
                if existing_brand and existing_brand in light_candidates:
                    light_row['suggested_sku'] = light_candidates[existing_brand][0].get('sku')
            res.append(light_row)

        elif c in {'PILOT_LIGHT', 'LIGHT'} or (has_light and c not in {'FUSE', 'FUSE_HOLDER'} and 'báo pha' in n):
            row['section'] = 'Đo lường & Giám sát'
            row['category'] = 'PILOT_LIGHT'
            if any(color in n for color in ('đỏ', 'vàng', 'xanh')):
                lamps_to_combine.setdefault(scope, []).append(row)
            else:
                if '3x' in s or '3 đèn' in n:
                    row['quantity'] = 3
                if str(row.get('spec') or '').strip().lower() in {'none', 'chưa xác định'}:
                    row['spec'] = None
                res.append(row)

        elif c in {'FUSE', 'FUSE_HOLDER'} or 'cầu chì' in n:
            row['section'] = 'Đo lường & Giám sát'
            row['category'] = 'FUSE'
            if '3x' in s or '3x' in obs or row.get('quantity') == 3:
                row['quantity'] = 3
            if str(row.get('spec') or '').strip().lower() in {'none', 'chưa xác định'}:
                row['spec'] = None
            res.append(row)

        else:
            res.append(row)

    for scope, panel_lamps in lamps_to_combine.items():
        # Gộp đèn màu lẻ theo từng tủ độc lập; không làm mất đèn của tủ khác
        has_pilot_light = any(
            (r.get('panel_code'), r.get('source_file_id'), r.get('source_page')) == scope
            and r.get('category') in {'PILOT_LIGHT', 'LIGHT'}
            for r in res
        )
        if not has_pilot_light:
            base = panel_lamps[0]
            combined_lamp = deepcopy(base)
            combined_lamp.update({
                'name': 'Đèn báo pha',
                'device_type': 'Đèn báo pha',
                'category': 'PILOT_LIGHT',
                'spec': 'Đèn báo pha',
                'quantity': sum(l.get('quantity') or 1 for l in panel_lamps),
                'unit': 'Cái',
                'tag': 'HL',
                'section': 'Đo lường & Giám sát',
                'technical_analysis': 'Đèn báo pha giám sát sự hiện diện điện áp các pha nguồn tổng.'
            })
            res.append(combined_lamp)

    return res
