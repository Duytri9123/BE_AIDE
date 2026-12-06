# Bộ Quy Tắc Bóc Tách & Phân Tích Sơ Đồ Điện Chuẩn (EL / AIDE)

> Tài liệu chuẩn hóa quy trình bóc tách (Takeoff), phân tích cụm khởi động (DOL / Star-Delta / VFD), chọn mã catalog và tối ưu chi phí token cho trợ lý EL.

---

## 1. Quy tắc chống thừa & chống sót thiết bị (Zero Duplicate / Zero Hallucination)

1. **Tách biệt phạm vi vật lý vs ghi chú chức năng (`record_kind`):**
   - Chỉ đếm khí cụ điện đóng cắt, bảo vệ, đo lường, điều khiển thực sự có ký hiệu hoặc ghi chú vật tư có số lượng rõ ràng (ví dụ: `"9 NÚT ẤN"`, `"2 QUẠT TẢN NHIỆT"`).
   - Các khối `MĐK / MẠCH ĐIỀU KHIỂN`, `DỰ PHÒNG / SPARE` (nếu chỉ là ghi chú chưa vẽ CB), tín hiệu `BMS / ON / OFF / TRIP`, vỏ tủ, thanh cái đồng, dây cáp, nhân công **không** được tạo thành dòng thiết bị bóc tách (`devices`).
   - Không lấy tên tủ ở cột phụ tải làm tủ chứa CB; hai đầu nối của một ký hiệu cầu chì là **1 thân cầu chì**; không dùng tổng số lượng để kết luận đủ (một thiết bị đếm đôi có thể che lấp một nhánh bị bỏ sót).
2. **Khử trùng đa vùng chồng lấn (`regional_takeoff.py` & `el_agent.py`):**
   - Khi cắt ảnh thành nhiều vùng ngang/dọc, thiết bị nằm ở biên cắt có thể xuất hiện ở 2 vùng kề nhau.
   - Bắt buộc khử trùng theo cả **tọa độ box chồng lấn** lẫn **fallback danh tính rõ ràng** (cùng tủ/trang/file + cùng họ thiết bị + thông số tương thích + trùng `tag` hoặc trùng `connected_load` nguyên văn), kể cả khi `symbol_box_2d` hoặc `source_evidence_ids` bị thiếu trên PDF/ảnh.
   - Không gộp 2 nhánh vật lý khác nhau chỉ vì trùng `spec` nếu khác vị trí / khác `tag` / khác `connected_load`.
3. **Cầu chì & Đèn báo pha (`metering_pilot_lights.py`):**
   - Cầu chì (`FUSE`, ví dụ `3x2A-250V`) và Đèn báo pha (`PILOT_LIGHT`, ví dụ `Đ V X` / `R Y B`) là 2 dòng độc lập.
   - Tuyệt đối không coi mọi chuỗi dòng điện thông thường (như `20A`, `16A`) trên nhãn đèn báo là bằng chứng có cầu chì; chỉ tách dòng cầu chì khi có từ khóa `cầu chì / fuse / FU` hoặc ký hiệu đa cầu chì dạng `3x2A` **và** tủ đó chưa có dòng `FUSE` riêng.
   - Khi gộp đèn báo pha lẻ (`Đỏ`, `Vàng`, `Xanh`), phải gộp **theo từng tủ** `(panel_code, source_file_id, source_page)`, không gộp xuyên tủ.
4. **Cụm đo lường chưa rõ số vật tư vật lý:**
   - Nếu sơ đồ chỉ vẽ 1 ký hiệu `CT` hoặc `AS` chung mà không ghi hệ số (`3x`, `3 quả`), giữ `quantity=1, unit="Cụm"` và gắn cờ rà soát; không tự nhân thành `3 Cái` chỉ vì mạch 3 pha.

---

## 2. Quy tắc chuẩn hóa thông số kỹ thuật (`AT/AF`, `Icu`, `Poles`, `Cable`) — Không tự bịa thông số mặc định

1. **Phân biệt dòng cắt danh định `AT` và cỡ khung `AF`:**
   - Chuỗi như `MCB 1P 10AT/63AF IC>=4.5kA` có dòng định mức **`In = 10 A`** (từ `10AT`), **không** lấy `63AF` làm `in_a`.
   - Mọi bộ trích thông số (`scoped_takeoff`, `cad_source_evidence.signature`, `takeoff_pricebook`, `quotation_selection`) phải nhận diện đồng nhất `A` và `AT` (`\d+(?:[.,]\d+)?\s*A(?:T\b|\b)`), tuyệt đối không để `in_a = None` dẫn đến gán sai mã.
2. **Tách dây tiếp địa khỏi cáp lực khi xác định số pha:**
   - Với cáp có dây tiếp địa đi kèm như `Cu/Mica/XLPE/Fr-PVC (3x2.5) + Cu/PVC (1x2.5)E`, phải loại phần `+(1x2.5)E` / `+(E)...` trước khi kiểm tra số lõi lực (`3x` → 3 pha, `1x`/`2x` → 1 pha).
   - Ưu tiên thứ tự xác định pha/điện áp cho động cơ & bộ khởi động:
     1) Điện áp / số pha ghi rõ trên nhánh tải (`380V` / `220V`, `3P` / `1P`).
     2) Số cực CB thượng nguồn (`upstream.poles >= 3` → `3P 380V`; `1P / 1P+N / 2P` → `1P 220V`).
     3) Số lõi phần cáp lực (sau khi bỏ dây PE/E).
3. **Không bịa thông số & mã/giá cứng khi bản vẽ thiếu dữ liệu (`standard_device_catalog.py` & `scoped_takeoff.py`):**
   - Không tự điền cứng thông số khi sơ đồ không ghi (như `220VAC` cuộn hút, `50kVAr` tụ bù, `150/5A` CT khi không có át tổng có `in_a`, `0-500V`, `0-150A`, `Ø80mm`, `7 vị trí`, `200-240VAC` cuộn cắt, `24h 16A` Timer) — ngoại trừ quy ước người dùng đã chốt rõ cho đèn báo pha (`2A` khi để trống).
   - CT chỉ được suy luận tỷ số `{in_a}/5A` khi cùng tủ thực sự có át tổng (`ACB/MCCB/MCB`) mang giá trị `in_a` rõ ràng; mọi thiết bị thiếu thông số phải giữ trống và đưa vào danh mục cần rà soát.
   - Tra cứu mã hàng/giá từ `takeoff_pricebook.published_rows()` theo dữ liệu bảng giá đã công bố; **không** dùng từ điển mã cố định theo vài hãng hoặc tự bịa đơn giá.

---

## 3. Quy tắc phân tích cụm khởi động & hoàn thiện mạch động lực – điều khiển đầy đủ (Không Hardcode, Không Bóc Cho Có)

1. **Nguyên tắc cốt lõi:**
   - Tuyệt đối **không hardcode** cố định bộ mã hàng SKU hay nhồi công tắc chuyển mạch 3 vị trí / rơ le máy móc cho mọi mạch.
   - **Đồng thời không "bóc cho có":** Một cụm khởi động (`DOL / Star-Delta / Reversing / VFD / Soft-Starter`) khi bóc tách/lập BOM tủ điện **phải tạo thành một mạch động lực và điều khiển vận hành được đầy đủ** (bao gồm cả nút nhấn thao tác, đèn báo chạy/sự cố, bảo vệ mạch điều khiển — trừ các phần tử đã tách thành dòng độc lập trên cùng tủ).
2. **Cơ chế hoàn thiện 2 lớp theo ngữ cảnh (`assess_takeoff_devices` + `motor_starter_context.py`):**
   - **Lớp 1 — Đọc trực tiếp & AI phân tích mạch (`assess_takeoff_devices`):** Luôn chạy AI đánh giá cho các cụm khởi động chưa có `device_assessment`, đọc ảnh + ghi chú `MĐK` + danh sách thiết bị đã tách riêng trên tủ (`panel_controls`) để xác định thành phần điều khiển phù hợp đúng ngữ cảnh tải.
   - **Lớp 2 — Hoàn thiện khoảng trống chức năng (`completeness_gaps` -> `basis='circuit_completion'`):**
     - **Tầng động lực:** `Contactor` + `Rơ le nhiệt` tính đúng theo số pha, điện áp và dòng động cơ thực tế.
     - **Bảo vệ mạch điều khiển (`CONTROL_PROTECTION`):** Bổ sung 1 dòng bảo vệ ĐK dùng chung theo tủ nếu tủ chưa tách dòng cầu chì/MCB ĐK riêng.
     - **Nút nhấn vận hành (`PUSH_BUTTON_ON` / `PUSH_BUTTON_OFF`):** Bổ sung đủ cho nhánh vận hành an toàn nếu trên tủ chưa tách dòng nút nhấn riêng (ví dụ chưa có `"9 NÚT ẤN"`).
     - **Chuyển mạch & Rơ le (`SELECTOR`, `RELAY`, `ALTERNATING_RELAY`, `PHASE_RELAY`):** **Chỉ** tự động đưa vào khi ngữ cảnh mạch/tải hoặc yêu cầu có chế độ tự động, chuyển chế độ, phao/cảm biến, `BMS` hoặc bơm luân phiên (3P).
     - **Đèn báo vận hành & cảnh báo (`INDICATOR` ON / TRIP):** Bổ sung đèn báo chạy và cảnh báo quá tải `TRIP` nếu cụm/tủ chưa có dòng đèn báo riêng cho nhánh khởi động.
   - **Yêu cầu thiết kế tủ mới theo mô tả.** Lập danh mục thiết bị trước khi tra mã và giá. Lưu dưới dạng phương án đề xuất, kèm giả định, tín hiệu hiện trường và thông số còn thiếu. Một dòng khí cụ đã tách riêng giữ nguyên khi chuyển sang báo giá.
   - **Đối chiếu mã catalog động:** Toàn bộ mã thiết bị trong cụm tra qua `takeoff_pricebook.match_device` trên bảng giá đã công bố; chưa khớp mã thì giữ `part_number=''` và trả ứng viên `catalog_candidates`.

### Ca nghiệm thu tủ bơm luân phiên

Với yêu cầu “làm 1 tủ bơm luân phiên”, phương án ban đầu giả định hai bơm khởi động trực tiếp, mỗi lần chạy một bơm, đổi ưu tiên theo từng chu kỳ. Bộ điều khiển nhận một tiếp điểm yêu cầu chạy từ hiện trường. Mỗi bơm có chế độ tay qua nút chạy tự giữ và nút dừng.

| Phạm vi | Thiết bị cần thấy trong danh mục đề xuất |
|---|---|
| Dùng chung | 1 CB tổng, 1 bảo vệ nguồn điều khiển, 1 bộ điều khiển luân phiên và 1 cụm cầu đấu nhận lệnh |
| Mỗi bơm | 1 CB nhánh, 1 contactor có tiếp điểm phụ và 1 rơ le nhiệt có tiếp điểm báo lỗi |
| Thao tác và hiển thị mỗi bơm | 1 chuyển mạch Tay–0–Tự động, 1 nút chạy, 1 nút dừng, 1 bộ rơ le trung gian, 1 đèn chạy và 1 đèn lỗi |
| Khi chọn phương án nguồn ba pha | 1 rơ le giám sát pha, 3 đèn báo pha và 3 bộ cầu chì cho ba đèn |

Với hai bơm và nguồn chưa xác định số pha, ca này có **22 dòng**. Khi người dùng chỉ định PLC, biến tần, chế độ chạy bù hoặc phao có sẵn, lập và đối soát lại theo chức năng thực tế. Ví dụ, PLC đã đảm nhận luân phiên thì tính một PLC cho chức năng này. Phạm vi cấp phao hoặc cảm biến, nguồn điều khiển và thông số nhãn động cơ cần chốt trước khi chọn mã.

Khi đọc SLD, đối chiếu riêng từng chức năng. Đèn báo pha và cầu chì của nó thuộc mạch chỉ thị nguồn. Một đèn RUN đã tách riêng cho bơm 1 chỉ đáp ứng phần hiển thị chạy của bơm 1. Thiết bị dùng chung ghi số lượng theo tủ, kể cả khi dòng cụm khởi động đại diện cho nhiều bộ.

Chạy hồi quy từ thư mục BE_AIDE bằng `venv/Scripts/python.exe -m unittest scripts.verify_cabinet_takeoff -v`.

---

## 4. Quy tắc tối ưu Token & Tốc độ xử lý AI

1. **Fast-path 0 token cho hội thoại xã giao thuần túy:**
   - Các câu chào, hỏi danh tính, tính năng, cảm ơn, tạm biệt (`Hi`, `Bạn là ai`, `Cảm ơn`, `Bye`...) trả lời ngay ở 0 token kể cả khi đã có lịch sử hội thoại; chỉ đi qua `resolve_request` với các câu xác nhận ngắn mơ hồ (`ok`, `vâng`, `chuẩn rồi`) khi trợ lý vừa hỏi xác nhận.
2. **Thu gọn ngữ cảnh tool cho câu hỏi đọc hiểu (`intent == 'conversation'`):**
   - Không nhồi toàn bộ 70+ OpenAPI schema (catalog, thư viện CAD, export) vào prompt khi người dùng chỉ hỏi thông tin bản vẽ hoặc phân tích kỹ thuật SLD. Chỉ cấp `read_project_sources` + tool đọc dự án/phân tích/BOM liên quan.
3. **Loại bỏ kiểm chứng trùng lặp & tối ưu ảnh/prompt Vision:**
   - `ScopedValidation` tái sử dụng kết quả khi đã hoàn tất kiểm phủ toàn ảnh (`coverage.status=='passed'`) và kiểm crop thiết bị, không bắn lại 2 lượt `verify_takeoff` toàn ảnh dư thừa (các thiếu sót mềm giữ nguyên trạng thái `needs_review`).
   - Giới hạn kích thước ảnh hợp lý (`normalize_vision_image_bytes` cap 2200px cho ảnh thường, JPEG Q85), thu gọn collage `device_crop_audit` (`1600×560`, `batch_size=8`), bỏ lặp prompt giữa `scoped_takeoff` & `regional_takeoff`, và chỉ chạy `check_overlap_geometry` khi phát hiện nghi vấn trùng biên vùng.
   - `assess_takeoff_devices` chỉ chạy cho dòng thiếu `technical_analysis` hoặc cụm khởi động chưa có `device_assessment`.
4. **Tính toán vỏ tủ & thanh cái (Busbar) kết hợp báo giá:**
   - Khi người dùng yêu cầu tính kích thước vỏ tủ, thanh cái và lập bảng báo giá trong cùng một lượt, chạy trực tiếp `BomOrchestratorService.calculate_full_bom` theo từng tủ để điền vào báo giá và tóm tắt kỹ thuật (0 token AI phát sinh).

---

## 5. Checklist nghiệm thu trước khi chốt kết quả

- [ ] Tổng số dòng thiết bị khớp đúng tổng số ký hiệu + ghi chú vật tư có số lượng trên từng tủ (không lặp thiết bị biên vùng, không lẫn `MĐK`/`vỏ tủ`/`cáp`).
- [ ] Các CB có ký hiệu `AT/AF` (ví dụ `10AT/63AF`, `32AT/63AF`) có `in_a` bằng đúng giá trị `AT`, không nhầm `AF`, không gán nhầm mã `16A`.
- [ ] Cụm `DOL` / khởi động động cơ dùng đúng pha/điện áp thực (`+(1x2.5)E` không kéo về `1P 220V`), không tự gán cứng phụ kiện điều khiển, không tự bịa mã SKU/giá ngoài bảng giá công bố hay thông số mặc định khi bản vẽ không ghi.
- [ ] Cầu chì và đèn báo pha tách 2 dòng độc lập theo từng tủ; không sinh cầu chì ảo và không làm mất đèn báo ở tủ thứ 2 trở đi.
- [ ] Câu chào / câu hỏi thông tin bản vẽ không phát sinh `devices` giả và tiêu thụ token ở mức tối thiểu.
