# Chỉ lưu nguồn được trích dẫn và kiểm tra lại trước khi lưu

Mỗi `DraftSourceSnapshot` thuộc một phiên bản bản nháp, giữ mã tham chiếu, loại nguồn, ID gốc nếu có, người nói, thời điểm, phiên bản nguồn nếu có và nội dung lúc trích xuất. Nhờ vậy bác sĩ đối chiếu được từng mục mà không cần sao chép toàn bộ chat.

Kiểm tra lại nguồn khi tải bản nháp và trước khi lưu hồ sơ có dùng bản nháp. V1 phát hiện thay đổi tại các lần kiểm tra này. Không theo dõi liên tục từng sự kiện Stream.

| Khi phát hiện | Xử lý |
| --- | --- |
| Chỉ có tin mới | Cảnh báo, cho xem tin mới và cho phép tiếp tục hoặc tạo lại. |
| Nguồn trích dẫn bị sửa hoặc xóa trước khi duyệt | Chặn áp dụng và duyệt toàn bộ phiên bản, kể cả khi đã đưa vào form. Yêu cầu tạo lại. Xóa nội dung bản chụp của nguồn đã xóa. |
| Chưa xác minh được nguồn | Cho thử kiểm tra lại. Chặn áp dụng và duyệt trong lúc chưa xác minh, không coi lỗi đọc là bằng chứng nguồn đã bị xóa. |
| Nguồn của bản đã duyệt thay đổi hoặc bị xóa | Giữ bản chụp để đối chiếu trên dữ liệu giả lập, cảnh báo và giữ nguyên hồ sơ. |

Luôn bảo toàn nội dung đang sửa và cho phép lưu thủ công. Chấp nhận tạo lại cả bản nháp dù chỉ một mục bị ảnh hưởng để tránh phải quản lý trạng thái xác minh từng mục.
