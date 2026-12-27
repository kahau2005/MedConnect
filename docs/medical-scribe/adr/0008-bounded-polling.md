# Theo dõi yêu cầu bằng polling có giới hạn

Mobile giữ mã yêu cầu nhận từ API và đọc trạng thái qua GET có kiểm tra quyền, ví dụ mỗi 2 giây khi form đang mở. Khi `SUCCEEDED`, đọc bản nháp tương ứng. Khi `FAILED`, hiển thị lỗi và cho phép thử lại.

Dừng polling khi yêu cầu kết thúc, đóng form, app vào nền hoặc hết thời gian chờ của client. Mở lại form hoặc quay lại app thì đọc trạng thái mới nhất nếu còn mã yêu cầu. Hết thời gian chờ trên mobile không hủy task hay tự tạo yêu cầu mới.

Chấp nhận thêm vài lượt GET và độ trễ tới lần kiểm tra kế tiếp để chỉ duy trì một cách theo dõi. Stream vẫn cung cấp hội thoại. V1 không gửi sự kiện riêng cho Scribe.
