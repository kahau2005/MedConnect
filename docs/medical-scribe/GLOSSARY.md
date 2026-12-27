# MedConnect — AI Medical Scribe

Các thuật ngữ dưới đây chỉ áp dụng cho tính năng hỗ trợ bác sĩ ghi chép trong buổi khám.

## Language

### Ghi chép trong buổi khám

**Lý do đặt lịch**:
Thông tin bệnh nhân cung cấp khi đặt lịch về vấn đề muốn trao đổi với bác sĩ. Nội dung này phản ánh lời kể tại thời điểm đặt lịch.

**Bản nháp triệu chứng**:
Ghi chú do AI soạn từ **Lý do đặt lịch** và tin nhắn văn bản giữa bác sĩ và bệnh nhân của cùng lần khám để bác sĩ xem xét. Chỉ tạo phiên bản khi đã có kết quả hợp lệ. Bản nháp có thể mô tả cả diễn biến và những triệu chứng bệnh nhân phủ nhận.

**Triệu chứng lâm sàng**:
Nội dung bác sĩ ghi nhận về triệu chứng và diễn biến liên quan trong lần khám. Bác sĩ có thể tự viết hoặc sử dụng **Bản nháp triệu chứng**.

**Mục ghi chú**:
Một thông tin trong **Bản nháp triệu chứng** mà bác sĩ có thể xem xét và chọn riêng, chẳng hạn “Đau đầu khoảng 4 ngày”.

**Nguồn đối chiếu**:
Tin nhắn hoặc **Lý do đặt lịch** làm căn cứ cho một **Mục ghi chú**. Có thể cần nhiều nguồn để hiểu trọn ý, chẳng hạn câu hỏi của bác sĩ và câu trả lời ngắn của bệnh nhân.

**Thông tin cần xác minh**:
Những lời kể có vẻ mâu thuẫn mà chưa thể giải thích bằng diễn biến theo thời gian hoặc lời đính chính.

**Câu hỏi chưa được trả lời**:
Câu hỏi hoặc một phần câu hỏi bác sĩ đã đặt ra nhưng bệnh nhân chưa giải đáp trong hội thoại.

**Bản nháp đã cũ**:
**Bản nháp triệu chứng** chưa bao gồm tin nhắn mới xuất hiện sau thời điểm lấy dữ liệu để soạn bản nháp.

**Nguồn trích dẫn đã thay đổi**:
Nguồn đã bị sửa hoặc xóa so với lúc trích xuất. Khác với trường hợp chỉ có tin mới, thay đổi này chặn áp dụng và duyệt cả bản nháp chưa duyệt.

**Bản chụp nguồn**:
Nội dung của **Nguồn đối chiếu** tại thời điểm lấy dữ liệu để tạo một phiên bản **Bản nháp triệu chứng**.

**Áp dụng bản nháp**:
Đưa các **Mục ghi chú** đã chọn vào nội dung bác sĩ đang soạn. Bác sĩ vẫn có thể sửa hoặc hoàn tác trước khi lưu.

**Bản nháp đã duyệt**:
**Bản nháp triệu chứng** mà bác sĩ đã sử dụng khi lưu hồ sơ thành công. Việc duyệt không có nghĩa bác sĩ đồng ý với mọi **Mục ghi chú**.

**Yêu cầu tạo bản nháp**:
Thao tác bác sĩ yêu cầu soạn **Bản nháp triệu chứng** cho một lần khám. Yêu cầu có thể trả về một phiên bản sẵn có hoặc tạo phiên bản mới.

**Khóa gửi lại (`Idempotency-Key`)**:
Mã mobile dùng lại khi gửi lại cùng thao tác. Mỗi yêu cầu chỉ lưu khóa ban đầu. [Khóa phụ khi gộp](adr/0007-generation-requests.md) không được lưu.

**Phương án A**:
Kết quả trích xuất của Gemini sau khi kiểm tra cấu trúc, vai trò và mã nguồn. Chưa kiểm chứng ngữ nghĩa bằng model thứ hai.

**Phương án C**:
Kết quả A sau khi Decision API kiểm tra từng nhận định dựa trên các nguồn được trích dẫn. C chỉ lọc thông tin, không bổ sung hoặc viết lại lời kể.
