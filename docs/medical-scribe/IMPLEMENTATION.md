# AI Medical Scribe v1 — Kế hoạch triển khai

Phạm vi chỉ gồm Medical Scribe. Đã chốt thiết kế và tám phase. Triển khai [Django app riêng với pipeline Python độc lập](adr/0009-django-app.md), dùng [Google Gen AI SDK và Pydantic](adr/0010-direct-gemini-sdk.md).

Đọc [đặc tả Scribe](../../AI-FEATURES.md#1-ai-medical-scribe), [thuật ngữ](GLOSSARY.md), [các quyết định](adr/) và [kế hoạch đánh giá](EVALUATION.md) trước khi triển khai.

## Chạy thử Phase 2–4

Dùng dữ liệu giả lập. Cấu hình `GEMINI_API_KEY` ở backend và giữ cấu hình Stream hiện có. `SCRIBE_MODEL` mặc định là `gemini-3.5-flash-lite`. API và worker cần cùng cấu hình và cùng database. Dùng Redis cho `CELERY_BROKER_URL` và đặt `REDIS_CACHE_URL` để chia sẻ hạn mức giữa các tiến trình API.

Trong `medconnectapis/`, chạy `uv sync --locked`, kiểm tra DB đích rồi chạy `uv run manage.py migrate` trên DB demo. Khởi động `uv run manage.py runserver` và `uv run celery -A medconnectapis worker -l INFO` ở hai terminal. Trỏ mobile tới API này. Mở chat của lần khám `PENDING` bằng tài khoản bác sĩ phụ trách, vào **Cập nhật chẩn đoán** và bấm **Tạo ghi chú từ chat**.

- Chạy riêng pipeline bằng `uv run python -m pytest -q medical_scribe/tests/test_ai.py`. Bộ test dùng phản hồi giả, không cần API key.
- Chạy toàn bộ backend bằng `uv run python -m pytest --ds=medconnectapis.settings -q medconnectapp/tests medical_scribe/tests` trên DB thử nghiệm. Trong `medconnectmobile/`, chạy `bun test`.
- Mobile giữ lựa chọn trong bộ nhớ của form. Kiểm tra nguồn khi tải lại. Tin không được trích dẫn đến giữa lúc gửi yêu cầu và lúc worker đọc chat có thể được hiển thị là tin mới. Thiếu tin trong kết quả đọc chưa đủ để kết luận đã xóa.

## Tổ chức từng phase

Người dùng chọn model cho từng vai trò theo phase. Trong phase được giao, Codex tự quyết định cách phân rã công việc, quản lý context và kiểm chứng theo tiêu chí nghiệm thu. Implementer viết code, test và sửa lỗi. Reviewer bắt đầu với context mới, chỉ nhận yêu cầu, ràng buộc, tiêu chí nghiệm thu và quyền đọc code. Khi sửa và review lại, ưu tiên tiếp tục đúng cuộc hội thoại của từng vai trò.

Codex đánh giá findings, điều phối sửa và tự xác minh kết quả cuối. Báo phần đã kiểm chứng, phần chưa xác minh và vấn đề còn mở. Dừng ở ranh giới phase để người dùng chọn model tiếp theo. Không tự làm thay implementer, đổi model, vượt quyền, commit hoặc push.

## Ranh giới code

App `medical_scribe` dùng chung backend, database, Django Admin và Celery với MedConnect. Các lớp tích hợp phụ trách quyền, ORM, transaction, nhận việc và đọc Stream. `medical_scribe/ai/` nhận dữ liệu đã chuẩn hóa qua kiểu dữ liệu rõ ràng, nhận các dependency tường minh và trả kết quả có cấu trúc. Có thể import và kiểm thử pipeline mà không cần khởi tạo Django, kết nối database hay khởi động worker.

## Phạm vi và tiêu chí nghiệm thu

| Phase | Phạm vi | Kiểm tra trước khi kết thúc |
| --- | --- | --- |
| 1 | Ba model, migration, chuyển trạng thái, quyền và Admin chỉ đọc | Kiểm tra migration trên DB thử nghiệm, một yêu cầu đang chạy mỗi lần khám, khóa duy nhất, liên kết đúng bác sĩ và lần khám, quyền staff và superuser |
| 2 | Chuẩn hóa đầu vào, prompt, trích xuất tám nhóm và kiểm tra nguồn (A) | Test phủ định, đính chính, phân nhóm trùng, nguồn sai và prompt injection. Thử model thật sớm trên dữ liệu giả lập khi có quyền truy cập |
| 3 | API tạo và đọc trạng thái, Celery, Stream, cache, giới hạn và retry | Test gửi trùng, tạo lại, cache hit, gửi task sau commit, lỗi tạm thời, quyền bị thu hồi, timeout và kết quả đến muộn |
| 4 | Mobile tạo, polling có giới hạn, xem nguồn, duyệt từng mục và bỏ qua bản nháp | Test tin mới, nguồn sửa/xóa, hết thời gian chờ, đóng và mở lại form, app vào nền. Giữ nội dung nhập tay |
| 5 | Áp dụng, nối thêm, thay thế, hoàn tác và lưu | Kiểm tra lại nguồn trước khi lưu. Test lưu tay, lưu từ draft, xung đột hai thiết bị và rollback đồng thời hồ sơ và bản duyệt |
| 6 | Dataset, nhãn, bộ chấm điểm và kết quả A | Chạy thử với 20–30 hội thoại, kiểm tra nhãn và cách tách tập theo tình huống gốc trước khi mở rộng. Tái hiện kết quả trên đầu ra đã lưu |
| 7 | [So sánh A/C](EVALUATION.md) ngoài ứng dụng | Dùng chung kết quả trích xuất. Chốt cấu hình Decision API trên validation trước khi chạy test. Báo cáo chất lượng, độ trễ, chi phí và quyết định có tích hợp C |
| 8 | Review tích hợp, regression, hiệu năng, tài liệu và demo | Kiểm tra luồng hoàn chỉnh, đường nhập tay khi AI lỗi và các chức năng hiện có bị ảnh hưởng. Ghi rõ giới hạn thử nghiệm |

## Phạm vi thu gọn Phase 1

Phase 1 đã thu gọn còn `DraftGenerationRequest`, `ConsultationDraft` và `DraftSourceSnapshot`. Không cần bảng khóa phụ, lịch sử từng lần thử hay nhật ký sự kiện riêng. Giữ kiểm tra quyền, tính bất biến của bản gốc và các ràng buộc chống ghi sai hoặc ghi trùng.

Để logic worker và cache ở Phase 3, xử lý nguồn thay đổi ở Phase 4–5 và duyệt cùng lúc lưu hồ sơ ở Phase 5. Giữ các tình huống kiểm thử tương ứng cho đúng phase.

## Quy tắc xuyên suốt

- Các phase 1–5 dùng client giả khi cần trong kiểm thử tự động. Tách lần chạy provider thật khỏi bộ test mặc định. Chỉ dùng dữ liệu giả lập. Không đưa nội dung chat, khóa API hoặc thông tin xác thực vào log và báo cáo.
- Mỗi thông tin thuộc một nhóm, ưu tiên mâu thuẫn rồi thông tin chỉ có khi đặt lịch và giữ loại gốc. Lời nhắc chưa trả lời độc lập với ghi chú.
- Chỉ dùng lại phiên bản `READY` hợp lệ của đúng bác sĩ và lần khám, khớp cả dữ liệu lẫn cấu hình. **Tạo lại nội dung** bỏ qua cache nhưng vẫn [gộp thao tác đang chạy](adr/0007-generation-requests.md).
- Kết quả chậm không được ghi đè thao tác mới. Chỉ duyệt bản nháp khi hồ sơ được lưu thành công.
