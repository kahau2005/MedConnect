# Tách yêu cầu tạo khỏi phiên bản bản nháp

API tạo `DraftGenerationRequest` và gửi task Celery sau khi transaction commit. Worker kiểm tra quyền, đọc Stream và tra cache. Nhiều yêu cầu có thể trả về cùng một [bản nháp](0005-versioned-drafts.md). Yêu cầu thất bại không tạo bản nháp.

## Gửi lại và gộp yêu cầu

- Lưu một `Idempotency-Key` trên mỗi yêu cầu. Khóa duy nhất theo lần khám. Sau khi kiểm tra quyền và người tạo, gửi lại khóa đã lưu trả về chính yêu cầu đó, kể cả khi đã kết thúc.
- Database giới hạn một yêu cầu đang chạy trên mỗi lần khám bằng ràng buộc duy nhất trên `(appointment, active_slot)`. Dùng `TRUE` khi đang chạy, `NULL` khi kết thúc.
- Khóa mới trong lúc đang chạy được gộp vào yêu cầu hiện tại của cùng bác sĩ, kể cả khi yêu cầu tạo lại. Không lưu khóa phụ. Nếu gửi lại khóa phụ sau khi hoàn tất, có thể phát sinh yêu cầu mới và tốn thêm một lần gọi model khi bỏ qua cache. Chấp nhận giới hạn này để bỏ bảng ánh xạ khóa.

## Xử lý lỗi

Yêu cầu đi từ `QUEUED` sang `PROCESSING` rồi `SUCCEEDED` khi có kết quả. Cả hai trạng thái đang chạy đều có thể chuyển sang `FAILED`. Dùng timeout và retry có giới hạn của Celery cho lỗi tạm thời. Không lưu bảng từng lần thử, không cấp lease hay chạy Celery Beat riêng.

Khi đọc trạng thái hoặc yêu cầu tạo, kiểm tra hạn xử lý phía server. Chuyển yêu cầu đang chạy quá hạn sang `FAILED` bằng cập nhật có điều kiện để giải phóng chỗ. Nếu không ai truy cập, yêu cầu kẹt có thể còn trong DB tới lần truy cập tiếp theo.

Trước khi ghi kết quả, kiểm tra lại quyền và hạn xử lý. Gắn hoặc tạo bản nháp và chuyển yêu cầu còn hiệu lực từ `PROCESSING` sang `SUCCEEDED` trong cùng transaction. Nếu điều kiện ghi không còn đúng, rollback cả transaction. Task chạy trùng hoặc trả muộn không được tạo thêm phiên bản hay ghi đè kết quả.
