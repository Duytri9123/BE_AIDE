# Chọn form và bố trí tủ từ CatalogTB

## Đầu vào và nguồn hình học
- Giao diện gọi hãng là `brand`. Khi nguồn chưa ghi hãng, trường thương mại giữ trống (hoặc dùng `DEFAULT_BRAND` khi đối chiếu báo giá theo cấu hình), còn `Asian` chỉ là nhãn fallback tìm bao hình CAD khi chưa xác định hãng — không coi là tên nhà sản xuất. Thông tin web và hồ sơ hệ thống được đối chiếu riêng theo model, brand và thông số. Khớp model khác brand phải báo khác brand, không tự coi là đúng thiết bị hoặc đổi brand đã chốt.
- Sử dụng bao hình thiết bị và form trong `BE_AIDE/data/CatalogTB` (`CatalogTB/Form tủ`) cho phần bố trí CAD; đối chiếu mã thương mại và đơn giá từ `supplier_pricebooks.json`, `catalogtb_published_information.json` và `CatalogTB`.
- Bóc tách từng tủ, từng thiết bị vật lý và số lượng; tách thiết bị đi kèm thành vị trí lắp khi chúng có thân riêng. Không đếm timer/contactor hai lần giữa dòng chính và phụ kiện.
- Khi người dùng chọn cấu hình báo giá nguồn, ghép từng dòng với thiết bị sơ đồ trước khi đổi thông số. Giữ bằng chứng sơ đồ ban đầu, mã/hãng/số lượng báo giá và phần thêm mới. Không cộng hai BOM hoặc bỏ thiết bị chưa ghép. Giá trọn bộ tủ không phải đơn giá từng thiết bị.
- Lưu BOM sơ đồ và BOM thiết kế theo báo giá riêng. Chạy lại không thêm phụ kiện lần nữa. Chênh lệch đã được người dùng chọn theo báo giá là thay đổi được chấp nhận; vẫn phải kiểm tra hình học, đấu nối và tải của cấu hình mới.
- Nếu model chưa ghép được trong chỉ mục, kiểm tra file/block CAD nguồn và nhãn lân cận trước khi kết luận. `thiet_bi_can_ghep_model.json` là hồ sơ kiểm tra chưa hoàn tất, không phải thiết bị mới hoặc bằng chứng đã có CAD đúng mã. Không đổi tên block hãng khác để khớp báo giá.
- Hệ thống tự chọn CAD theo chức năng, loại thiết bị, hãng yêu cầu, số cực, model và tư thế lắp. Không yêu cầu người dùng chọn mặt CAD trong thẻ thiết bị.
- Lấy rộng/cao từ bao hình CAD theo mm; lấy sâu từ mặt bên cùng biến thể hoặc kích thước hồ sơ có nguồn. Không dùng khung trang, chữ chú thích hoặc mặt bên làm mặt trước. Kích thước hình học tham khảo không chứng minh dòng điện, khả năng cắt hoặc model chính xác.

## Chọn form theo bố trí thực tế
- Bố trí riêng từng tủ; ưu tiên form gốc phù hợp kiểu treo/đứng, trong/ngoài nhà, số cánh, bản lề và hướng dây vào.
- Thử bố trí thiết bị, rail, cọc đấu, đường dây/đồng và vùng thao tác trên các mặt trước khi chọn kích thước tủ. Chọn form nhỏ nhất đáp ứng bao hình và các vùng cần thiết; không chọn chỉ theo số lượng thiết bị.
- Kích thước vỏ trên sơ đồ là ràng buộc nguồn. Nếu không đủ chỗ, ghi rõ phần không phù hợp và đề xuất form lớn hơn; không âm thầm thay kích thước. Nếu báo giá và CAD gốc khác nhau, giữ riêng từng bằng chứng.
- Giữ hình học cơ khí nguồn, không co giãn thiết bị. Chỉ đổi kích thước form khi có quy tắc biến đổi hình học đã kiểm tra.
- Dành chỗ đi dây theo hướng đấu nối thực tế, bán kính uốn của dây đã chọn và yêu cầu nhà sản xuất. Không coi một khoảng cách mặc định là chuẩn cho mọi thiết bị.

## Các mặt và đường cấp điện
- Khi đọc mặt cắt, phân biệt hèm chặn/ép cánh, mặt gá thiết bị và mặt cánh thao tác. Không lấy mép đường bao tủ, màu nét hoặc đường tâm nét đứt làm mốc gá khi chưa đối chiếu handle CAD nguồn. Không mặc định hèm chịu được gá MCCB; phải có đố/tấm gá và lỗ liên kết thực tế.
- Lưu `mechanical_anchors` riêng cho từng form: `rebate`, `mounting_plane`, `inner_door_plane`; mỗi mốc có `depth_from_rear_mm`, `source_handles`, `verified`. Trục chiều sâu tính từ mặt sau về phía trước. Giá trị chưa xác minh để trống, không tự lấy chiều sâu tổng làm chiều sâu hữu dụng.
- Thân MCCB gá trên tấm/đố đã xác minh; tay gạt đi qua cánh trong theo yêu cầu hiện tại. Dùng bản vẽ lắp đúng model để xác định độ nhô thân, tâm lỗ, mặt thao tác và khoảng trục/tay gạt. Không tự thay tay gạt trực tiếp bằng bộ tay xoay kéo dài.
- Kiểm tra cả SIDE và E-SIDE: thân và đầu nối không chạm hèm/vỏ, cánh đóng mở không chạm thiết bị, khoảng thao tác theo phụ kiện thật. Chỉ kiểm tra vừa chiều sâu chưa đủ để duyệt chế tạo; còn lỗ gá, quỹ đạo bản lề, đầu cos, bán kính uốn dây và vật cản cơ khí.
- Phân biệt cánh ngoài 1st, cánh trong 2nd, tấm lắp và mặt bên; lỗ khoét/E-VIEW phải cùng tâm với thiết bị thao tác.
- RYB tương ứng RST. Cầu chì đèn đặt gần đường dây qua bản lề thực tế, có thể gần MCCB hoặc giữa cụm, nằm trong vùng hữu dụng và tránh vỏ/cánh khi đóng mở.
- MCB trên rail có thể đặt liền nhau theo bề rộng thật nếu nhà sản xuất cho phép. Không tự thêm khe hoặc máng khi phương án xương cá không cần.
- So sánh phương án dây lực và thanh đồng/xương cá theo đấu nối, dòng điện, chịu ngắn mạch, bảo trì và lượng đồng. Tối ưu số thanh và chiều dài nhưng không bỏ khoảng cách điện hay bảo vệ chạm trực tiếp.
- PE có thể là thanh đồng bố trí tương tự thanh cái. Không mặc định thanh tiếp địa nhỏ cho mọi tủ; kiểm tra tiết diện, chịu sự cố, số điểm nối và liên kết vỏ/cánh.

## Vòng kiểm tra bắt buộc
1. So BOM sơ đồ với báo giá và CAD gốc theo từng tủ, tag, loại, cực, thông số và số lượng; ghi chênh lệch có nguồn.
2. Kiểm tra CAD tạo ra: đủ thiết bị vật lý, đủ mặt, không thiếu nét, đúng hướng, đúng tâm thao tác/lỗ khoét, không chồng lấn, không vượt vùng lắp, đủ chiều sâu và đường dây.
3. Sửa nguyên nhân trong nhận diện, chọn CAD, chọn form hoặc bố trí; chạy lại và lưu kết quả từng vòng. Không đánh dấu đạt chỉ vì xuất được DXF.
4. Báo giá có thể lập trực tiếp từ kết quả bóc tách đã kiểm chứng; kích thước vỏ tủ và thanh cái được cập nhật bổ sung tự động khi tính thiết kế/CAD. Chỉ tạo file Excel khi người dùng yêu cầu xuất/tải xuống. Thiếu mã hoặc giá thì giữ trạng thái chưa có giá, không tự đặt giá bằng 0.
5. Nếu nguồn còn mâu thuẫn hoặc chưa đủ dữ liệu xác minh, nêu chính xác mục chưa đạt; không tự chuyển thành kết quả đã duyệt.
