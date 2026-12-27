# Lưu từng phiên bản bản nháp với metadata quan hệ và kết quả JSON

Một lần khám có thể phát sinh nhiều bản nháp, kể cả khi bác sĩ yêu cầu tạo lại từ cùng đầu vào. Giữ từng phiên bản riêng để đối chiếu đúng kết quả bác sĩ đã xem và lựa chọn của họ. Mã băm dùng để tìm kết quả có thể tái sử dụng, nên nhiều phiên bản có thể có cùng mã băm.

Lưu metadata thường truy vấn trong các cột quan hệ và lưu kết quả AI kèm phiên bản schema trong JSON. Cách này cho phép thay đổi các thuộc tính trích xuất mà không phải sửa bảng cho từng thay đổi, với đánh đổi là khi đọc bản cũ cần hiểu đúng schema tương ứng.

Chỉ tạo `ConsultationDraft` ở trạng thái `READY` sau khi trích xuất thành công. Bác sĩ có thể bỏ qua (`DISMISSED`) hoặc duyệt khi lưu hồ sơ (`APPROVED`). Cả hai là trạng thái cuối. [Yêu cầu tạo](0007-generation-requests.md) quản lý hàng đợi và lỗi. Độ mới của nguồn độc lập với trạng thái duyệt.

Lưu lựa chọn và nội dung cuối cùng trên đúng phiên bản cùng lúc lưu hồ sơ. Bản gốc, [nguồn trích dẫn](0006-cited-snapshots.md) và kết quả duyệt đủ để đối chiếu trong v1. Không lập nhật ký riêng cho từng lần chuyển trạng thái.
