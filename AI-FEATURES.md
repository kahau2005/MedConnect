# MedConnect — Ý tưởng và đặc tả sơ bộ cho ba tính năng AI

**Trạng thái** — Bản nháp để brainstorm và chốt phạm vi trước khi implement. Mốc code tham chiếu là `64c954f`. Các API, schema, lựa chọn model và tiêu chí bên dưới đều là đề xuất, trừ những phần được ghi rõ là hiện trạng.

## Định hướng đã thống nhất

| Ưu tiên | Tính năng                                       | Trải nghiệm muốn demo                                        | Năng lực SWE muốn thể hiện                                      |
| ------- | ----------------------------------------------- | ------------------------------------------------------------ | --------------------------------------------------------------- |
| Đợt 1   | [AI Medical Scribe](#1-ai-medical-scribe)       | Từ đoạn chat đến bản nháp có thể đối chiếu từng tin nhắn     | Xử lý bất đồng bộ, kiểm tra đầu ra, quản lý phiên bản           |
| Đợt 1   | [AI Appointment Agent](#2-ai-appointment-agent) | Tìm giờ trống qua nhiều lượt hội thoại rồi xác nhận đặt lịch | Thiết kế tool, truy vấn lịch, xử lý yêu cầu lặp và tranh chấp   |
| Đợt 2   | [Medical Record RAG](#3-medical-record-rag)     | Hỏi về lịch sử khám và mở đúng hồ sơ làm căn cứ              | Truy xuất kết hợp SQL và ngữ nghĩa, phân quyền, đồng bộ dữ liệu |

Hai tính năng đợt 1 có thể triển khai độc lập. Thứ tự trong tài liệu không ràng buộc thứ tự code. Có thể bắt đầu với Scribe để sớm có một đoạn demo trong màn hình chat hiện có. Với Agent, nên hoàn thiện API tìm giờ trống trước khi nối LLM.

Mục tiêu là cải thiện sản phẩm và có bằng chứng kỹ thuật cho CV SWE. Dự kiến giữ bullet benchmark tồn kho, cân nhắc thay hai bullet ZaloPay và reminders bằng kết quả của đợt 1. Giữ nguyên chức năng thanh toán và thông báo trong app. Train model trên Colab là tùy chọn. MCP, vector database và microservice riêng đều chưa được chốt.

## Nền tảng dùng chung

- Backend Django REST Framework, MySQL, Celery và Redis. Mobile dùng React Native và Stream Chat. Xem [router](medconnectapis/medconnectapp/urls.py), [models](medconnectapis/medconnectapp/models.py), [views](medconnectapis/medconnectapp/views.py), [permissions](medconnectapis/medconnectapp/perms.py) và [dịch vụ lịch khám](medconnectapis/medconnectapp/services/appointments.py).
- Đề xuất thử Gemini qua một lớp gọi model nhỏ ở backend. Xác minh quyền dùng API, quota và chi phí khi chọn provider. Có thể dùng fake client trả fixture trong test. Không đưa API key vào mobile.
- Backend xác định danh tính và quyền từ phiên đăng nhập. Nội dung chat, hồ sơ và output của LLM đều là dữ liệu đầu vào cần kiểm tra. Không dùng chúng để cấp quyền, chọn tài khoản hay thực thi SQL tùy ý.
- Dùng bệnh nhân, hội thoại và hồ sơ giả lập cho demo, benchmark và thử provider. Trước khi dùng dữ liệu thật, cần chốt dữ liệu được phép gửi ra ngoài, thời hạn lưu và cách xóa. Không ghi raw prompt, tin nhắn, hồ sơ hoặc token vào log.
- Đặt timeout, giới hạn số lần retry và số lần gọi model mỗi yêu cầu. Theo dõi latency, lỗi, token và chi phí theo tính năng. Luồng nhập liệu, đặt lịch và xem hồ sơ thủ công vẫn hoạt động khi AI lỗi.

## 1. AI Medical Scribe

Phase 1–4 đã có [backend Scribe](medconnectapis/medical_scribe/) và [giao diện duyệt bản nháp](medconnectmobile/components/ChatStream/DiagnosisModal.js). Bác sĩ có thể xem nguồn, chọn mục và bỏ qua bản nháp. Áp dụng vào ô triệu chứng, hoàn tác và duyệt khi lưu thuộc Phase 5. Xem [cách chạy](docs/medical-scribe/IMPLEMENTATION.md), [thuật ngữ](docs/medical-scribe/GLOSSARY.md) và [các quyết định kiến trúc](docs/medical-scribe/adr/).

### Người dùng và phạm vi

Mục tiêu sản phẩm là giảm công sức ghi chép của bác sĩ trong khi vẫn giữ độ chính xác. V1 không đo mức tiết kiệm thời gian hay thao tác của bác sĩ. Chỉ báo cáo các kết quả kỹ thuật đã đo trên dữ liệu giả lập.

- AI chỉ hỗ trợ ghi chép vào ô triệu chứng. Bác sĩ kiểm tra và quyết định nội dung lưu. AI không đề xuất chẩn đoán, xét nghiệm hoặc điều trị.
- Chỉ dùng lý do đặt lịch và tin nhắn văn bản của bệnh nhân và bác sĩ thuộc cùng lần khám. Không truy xuất hồ sơ cũ, đơn thuốc cũ, nguồn văn bản khác hay tệp đa phương tiện.
- Ghi nhận triệu chứng, vị trí, thời gian, tần suất, mức độ, yếu tố tăng giảm, phủ định, thuốc đã dùng và đáp ứng, tiền sử liên quan trực tiếp nếu được kể trong các nguồn trên.
- Triển khai trọn luồng mobile và backend cùng bộ đánh giá AI có thể chạy lại trên dữ liệu tiếng Việt giả lập có nhãn.

### Trải nghiệm bác sĩ

- [Chỉ tạo khi bác sĩ yêu cầu](docs/medical-scribe/adr/0001-on-demand.md). Mở form hoặc nhận tin nhắn mới không tự gọi AI.
- AI chuẩn hóa cách diễn đạt, giữ nguyên ý và mức độ chắc chắn của lời kể. Bác sĩ có thể [đối chiếu nguồn từng mục](docs/medical-scribe/adr/0002-evidence-per-item.md) ngay trong form.
- Các mục thông thường được chọn sẵn. Tách riêng thông tin chỉ có khi đặt lịch, mặc định bỏ chọn và ghi rõ thời điểm nếu bác sĩ chọn đưa vào.
- Khi áp dụng, nhóm nội dung theo tiêu đề trong cùng ô triệu chứng, ví dụ “Triệu chứng”, “Triệu chứng phủ nhận”, “Thuốc đã sử dụng”. Nếu ô đã có nội dung, cho bác sĩ chọn nối thêm, thay thế hoặc hủy. Hỗ trợ hoàn tác trước khi lưu.

**Hiện trạng.** [get_or_create_chatroom](medconnectapis/medconnectapp/utils.py) tạo channel theo appointment. [DiagnosisModal](medconnectmobile/components/ChatStream/DiagnosisModal.js) tải và lưu `symptoms` cùng `diagnosis`. `reason` là lý do bệnh nhân nhập lúc đặt lịch. Giữ riêng ba trường này. Bản nháp có cấu trúc cần chỗ lưu riêng nếu muốn giữ nguồn và lịch sử duyệt.

### Xử lý hội thoại và lưu bản nháp

- Khi bệnh nhân đính chính rõ ràng, dùng thông tin đã sửa và cho xem cả lời kể ban đầu lẫn lời đính chính. Nếu tình trạng thay đổi theo thời gian, ghi rõ diễn biến. Khi chưa thể giải thích mâu thuẫn, hiển thị các nguồn trong mục “Cần xác minh”, mặc định bỏ chọn.
- Liệt kê riêng những phần bác sĩ đã hỏi nhưng bệnh nhân chưa trả lời để bác sĩ có thể hỏi lại. Không tự đặt thêm câu hỏi, suy diễn câu trả lời hoặc đưa lời nhắc vào ô triệu chứng.
- Loại trực tiếp từng mục sai cấu trúc, thiếu nguồn, dẫn nguồn không hợp lệ hoặc bị phát hiện thiếu căn cứ. Không gọi lại LLM để sửa hay bổ sung nguồn. Giữ các mục hợp lệ. Nếu mọi mục đều bị loại, thông báo không thể tạo bản nháp đáng tin cậy. Chỉ ghi số lượng và loại lỗi khi theo dõi bước kiểm tra này.
- [Giữ bản nháp gốc và nguồn riêng với nội dung bác sĩ lưu](docs/medical-scribe/adr/0003-preserve-original-draft.md) để phục vụ đối chiếu sau này.
- Khi có tin mới, cảnh báo bản nháp đã cũ và cho xem tin mới. Bác sĩ có thể tiếp tục dùng bản cũ hoặc chủ động yêu cầu cập nhật. Luôn giữ nội dung nhập tay.

### Kiến trúc AI

- [Django app riêng với pipeline Python độc lập](docs/medical-scribe/adr/0009-django-app.md), dùng [Google Gen AI SDK và Pydantic](docs/medical-scribe/adr/0010-direct-gemini-sdk.md). Chọn model có sẵn qua `SCRIBE_MODEL`. Chưa chốt model cho benchmark. Không tự host hoặc fine-tune trong v1.
- **A là mặc định.** Gọi Gemini một lượt với structured output. Backend kiểm tra schema, vai trò người nói và ID nguồn. Giữ kết quả hợp lệ, không gọi model để sửa nguồn.
- **C chỉ thêm Decision API** vào đầu ra của A để kiểm chứng từng nhận định bằng chính nguồn được trích dẫn. [Đánh giá A/C](docs/medical-scribe/EVALUATION.md) ngoài ứng dụng trước khi quyết định có tích hợp C.
- Phạm vi tích hợp Gemini Developer API là demo và đánh giá với dữ liệu giả lập. [Điều khoản Gemini API](https://ai.google.dev/gemini-api/terms) cấm sử dụng trong thực hành lâm sàng. Cần đánh giá lại dịch vụ và điều khoản trước khi triển khai thực tế.

### Đầu vào và cấu trúc bản nháp

- Backend gán mã ngắn cho lý do đặt lịch (`r1`) và tin nhắn (`m1`, `m2`, …), giữ ánh xạ tới nguồn thật theo từng phiên bản đầu vào. Giữ vai trò người nói, thứ tự, nội dung và thời gian cần thiết để hiểu lời kể. Bỏ metadata thừa. Mã ngắn không ẩn danh thông tin trong nội dung.
- Chỉ chuẩn hóa cách diễn đạt khi rõ nghĩa. Không bổ sung kiến thức bên ngoài, kể cả suy ra hoạt chất từ tên thuốc hay phân loại chỉ số tự đo.
- Mỗi mục có các thuộc tính riêng và một danh sách nguồn chung. [ADR-0004](docs/medical-scribe/adr/0004-item-sources.md) giải thích cách kiểm chứng từng thuộc tính. Giao diện chỉ hiển thị nhóm có dữ liệu.

| Nhóm | Nội dung |
| --- | --- |
| `findings` | Triệu chứng được kể hoặc phủ nhận và các đặc điểm liên quan |
| `medication_history` | Thuốc đã dùng và đáp ứng |
| `relevant_history` | Tiền sử liên quan |
| `allergies` | Dị ứng được kể |
| `reported_vitals` | Chỉ số do bệnh nhân cung cấp, kèm đơn vị và thời điểm nếu có |
| `unconfirmed_booking_details` | Thông tin chỉ có khi đặt lịch |
| `unanswered_questions` | Phần bác sĩ đã hỏi nhưng chưa được giải đáp |
| `conflicts` | Lời kể mâu thuẫn chưa thể giải thích |

Mỗi thông tin chỉ xuất hiện một lần. Ưu tiên `conflicts`, sau đó `unconfirmed_booking_details`, cuối cùng là nhóm nghiệp vụ tương ứng. Giữ loại gốc trong `category` khi chuyển nhóm. `unanswered_questions` là lời nhắc độc lập.

### Lưu trữ và vòng đời

V1 có ba bảng. Trạng thái xử lý, trạng thái duyệt và độ mới của nguồn được theo dõi riêng.

| Bảng | Trách nhiệm |
| --- | --- |
| [DraftGenerationRequest](docs/medical-scribe/adr/0007-generation-requests.md) | Ghi lần khám, người yêu cầu, khóa gửi lại, tùy chọn tạo lại, thời điểm, lỗi và liên kết kết quả. `QUEUED → PROCESSING → SUCCEEDED`. Yêu cầu đang chờ hoặc đang xử lý có thể chuyển sang `FAILED`. |
| [ConsultationDraft](docs/medical-scribe/adr/0005-versioned-drafts.md) | Mỗi phiên bản mới bắt đầu ở `READY`. Chỉ chuyển sang `DISMISSED` khi bác sĩ bỏ qua hoặc `APPROVED` khi lưu hồ sơ thành công có dùng bản nháp. Lưu JSON gốc, lần khám, bác sĩ, số phiên bản, mã băm, phiên bản model/prompt/schema, token, độ trễ, thời điểm tạo và duyệt, lựa chọn và nội dung đã lưu. |
| [DraftSourceSnapshot](docs/medical-scribe/adr/0006-cited-snapshots.md) | Giữ bản chụp các nguồn được trích dẫn theo phiên bản. Kiểm tra lại khi tải bản nháp và trước khi lưu. |

- Chỉ dùng lại bản `READY` hợp lệ của cùng bác sĩ và lần khám khi khớp cả hai mã băm. `input_hash` bao gồm lý do đặt lịch, nội dung, người gửi, vai trò, thứ tự, thời gian và phiên bản tin nhắn. `config_hash` bao gồm model, prompt, schema và cấu hình kiểm chứng nếu có. **Tạo lại nội dung** bỏ qua cache.
- Nếu nguồn trích dẫn bị sửa hoặc xóa, chặn áp dụng và duyệt cả bản nháp chưa duyệt, yêu cầu tạo lại. Nếu chưa kiểm tra được nguồn, cho phép thử lại và lưu thủ công. Chỉ có tin mới thì cảnh báo và cho phép tiếp tục.
- Áp dụng chỉ thay đổi form. Đóng form chưa lưu giữ nguyên `READY`. Backend ghi nhận mục đã chọn và suy ra các mục bỏ chọn từ những mục có thể áp dụng của đúng phiên bản, loại trừ `unanswered_questions`. Bỏ chọn không đồng nghĩa với trích xuất sai.

### Xử lý nền và cập nhật đồng thời

- Mobile khóa nút khi chờ và dùng lại `Idempotency-Key` khi gửi lại cùng thao tác. Tạo lại dùng khóa mới. Database chỉ cho phép một yêu cầu đang chạy mỗi lần khám. [ADR-0007](docs/medical-scribe/adr/0007-generation-requests.md) mô tả việc gộp yêu cầu và giới hạn khi gửi lại khóa phụ.
- Sau commit, Celery kiểm tra quyền, đọc Stream, tra cache và chỉ gọi Gemini khi cần. Đặt timeout, thử lại tối đa hai lần với lỗi mạng, 429 hoặc 5xx tạm thời. Không thử lại khi thiếu dữ liệu, sai quyền, sai khóa API hoặc toàn bộ output sai schema.
- Khi đọc trạng thái hoặc yêu cầu tạo, đánh dấu yêu cầu quá hạn là `FAILED`. Kiểm tra lại quyền và chỉ ghi kết quả khi yêu cầu còn hiệu lực trong cùng transaction với việc tạo hoặc liên kết bản nháp.
- Mobile [polling có giới hạn](docs/medical-scribe/adr/0008-bounded-polling.md) qua API. Stream chỉ cung cấp hội thoại cho Scribe.
- Khi lưu triệu chứng hoặc chẩn đoán bằng tay hay từ bản nháp, gửi nguyên chuỗi `updated_at` đã đọc từ API, tránh mất độ chính xác khi chuyển qua JavaScript Date. Backend kiểm tra quyền, trạng thái và so sánh phiên bản ngay trong điều kiện ghi. Nếu phiên bản khác, trả 409 và giữ nội dung đang sửa trên mobile. Mọi thay đổi của lần khám có cập nhật `updated_at` đều có thể tạo xung đột, kể cả ngoài phần triệu chứng.
- Lưu hồ sơ, ghi nhận lựa chọn và chuyển bản nháp sang `APPROVED` trong cùng transaction khi sử dụng bản nháp.

### Quyền và dữ liệu

- Qua API Scribe, chỉ bác sĩ đang phụ trách được tạo khi lần khám ở trạng thái `PENDING`. Xem và áp dụng bản nháp còn yêu cầu đúng người tạo. Sau khi hoàn thành chỉ cho xem bản đã duyệt. Bệnh nhân, bác sĩ khác và quản trị viên không có quyền qua API Scribe.
- Django Admin chỉ cho đọc các model Scribe. Staff có quyền giám sát xem metadata vận hành và trạng thái. Chỉ superuser xem được nội dung bản nháp, bản chụp nguồn, lựa chọn của bác sĩ và nội dung đã lưu. Không cho tạo, sửa, xóa, thao tác hàng loạt hay phê duyệt thay bác sĩ, kể cả với superuser.
- Đồ án dùng dữ liệu giả lập. Giữ các bản nháp trong database, không chạy tác vụ dọn theo tuổi dữ liệu. [Quy tắc khi nguồn bị sửa hoặc xóa](docs/medical-scribe/adr/0006-cited-snapshots.md) vẫn áp dụng. Khi gửi Gemini chỉ bỏ metadata thừa, không che thông tin định danh trong nội dung văn bản.
- Với cả bước trích xuất và kiểm chứng, tách chỉ dẫn hệ thống khỏi nội dung không đáng tin cậy, bao gồm lý do đặt lịch, tin nhắn và dữ liệu model sinh. Không cấp quyền gọi tool, truy cập database hay hành động thay bác sĩ. Kết hợp structured output, Pydantic, đối chiếu nguồn, kiểm chứng ngữ nghĩa nếu được chọn và bác sĩ duyệt. Kiểm thử prompt injection ở cả hai bước, gồm yêu cầu bỏ qua chỉ dẫn, thêm triệu chứng và tạo nguồn giả.
- Giới hạn tần suất tạo theo tài khoản bác sĩ bằng DRF throttling và Redis, ngưỡng cấu hình được. Trả 429 kèm `Retry-After`. Giới hạn kích thước đầu vào và số lượt gọi provider mỗi yêu cầu. Không có hạn mức riêng theo lần khám ở worker.

### Luồng demo

1. Trong buổi khám đang diễn ra (`PENDING`), bệnh nhân nhắn “Em đau đầu 4 ngày rồi”. Bác sĩ hỏi “Có sốt hay buồn nôn không?”. Bệnh nhân đáp “Không sốt, đôi lúc hơi chóng mặt”.
2. Bác sĩ mở form chẩn đoán và bấm **Tạo ghi chú từ chat**. App hiển thị trạng thái xử lý, vẫn cho nhập tay.
3. Bản nháp ghi nhận đau đầu 4 ngày, đôi lúc chóng mặt và phủ nhận sốt. Buồn nôn chưa được trả lời nên không được đánh dấu là có hoặc không. Nhấn vào một chi tiết để xem tin nhắn gốc.
4. Bác sĩ sửa, bỏ qua hoặc áp dụng bản nháp vào form. Chỉ thao tác **Lưu** mới cập nhật hồ sơ. Bác sĩ tự chọn chẩn đoán.

### Thiết kế đề xuất

| API mới                                              | Hành vi                                                                                                                                      |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST /appointments/{id}/note-drafts/`               | Kiểm tra bác sĩ phụ trách và trạng thái buổi khám. Trả mã yêu cầu và trạng thái, dùng HTTP 202 nếu đang xử lý. |
| `GET /appointments/{id}/note-draft-requests/{request_id}/` | Kiểm tra quyền và liên kết với lần khám. Trả trạng thái và bản nháp tương ứng khi sẵn sàng. Mobile kiểm tra định kỳ khi chờ hoặc đọc lại khi quay lại form. |
| `POST /appointments/{id}/note-drafts/{draft_id}/dismiss/` | Bác sĩ tạo bản nháp có thể bỏ qua bản `READY` trong buổi khám `PENDING` mình đang phụ trách. Trả HTTP 204. |
| `PATCH /appointments/{id}/` hiện có, đề xuất mở rộng | Khi lưu từ draft, gửi thêm draft ID và phiên bản hồ sơ đã đọc. Kiểm tra lại quyền, trạng thái và phiên bản trước khi lưu phần bác sĩ đã sửa. |

Ví dụ output rút gọn từ ba tin nhắn ở trên, theo thứ tự m1, m2, m3.

```json
{
  "findings": [
    { "symptom": "Đau đầu", "duration": "4 ngày", "status": "reported", "sources": ["m1"] },
    { "symptom": "Chóng mặt", "frequency": "Đôi lúc", "severity": "Hơi", "status": "reported", "sources": ["m3"] },
    { "symptom": "Sốt", "status": "denied", "sources": ["m3"] }
  ],
  "medication_history": [],
  "relevant_history": [],
  "allergies": [],
  "reported_vitals": [],
  "unconfirmed_booking_details": [],
  "unanswered_questions": [
    { "text": "Bệnh nhân chưa trả lời về buồn nôn", "sources": ["m2", "m3"] }
  ],
  "conflicts": []
}
```

- Kiểm tra phân trang và cách Stream trả về tin đã sửa hoặc xóa.
- Gộp request trùng khi job đang chạy. Job cũ không được ghi đè draft mới.
- Validate schema, vai trò người nói và ID nguồn. ID hợp lệ chỉ chứng minh tin nhắn tồn tại. Cần đánh giá riêng xem nội dung nguồn có hỗ trợ nhận định hay không.
- Nếu có tin mới hoặc form đã thay đổi, báo rõ cho bác sĩ trước khi áp dụng. Nếu hồ sơ đã được lưu từ thiết bị khác, báo conflict và giữ nội dung đang sửa. Không dùng riêng trạng thái appointment để phát hiện hai lần sửa cùng trạng thái.

### Nghiệm thu và đo lường

- Test hội thoại trống, phủ định, bệnh nhân đính chính, câu hỏi chưa trả lời, người bệnh nhắc đến người thân, nguồn không tồn tại và provider timeout.
- Hai lần nhấn liên tiếp không tạo hai kết quả cạnh tranh. Bác sĩ khác và bệnh nhân không đọc được draft. Job hoàn thành muộn không tự thay đổi hồ sơ.
- [Đánh giá A/C](docs/medical-scribe/EVALUATION.md) bắt đầu với 20–30 hội thoại tiếng Việt giả lập. So sánh precision, recall, tỷ lệ nhận định thiếu căn cứ, p95 latency và chi phí trước khi cân nhắc dùng Decision API trong ứng dụng.

Xem [kế hoạch triển khai tám phase](docs/medical-scribe/IMPLEMENTATION.md).

## 2. AI Appointment Agent

### Người dùng và phạm vi

Bệnh nhân muốn tìm lịch theo chuyên khoa, bác sĩ và thời gian bằng tiếng Việt, thay đổi điều kiện qua nhiều lượt rồi xác nhận một lịch cụ thể. MVP phục vụ đặt lịch mới cho chính tài khoản đăng nhập. Chưa hỗ trợ đặt hộ, đổi/hủy lịch, thanh toán qua agent hay suy đoán chuyên khoa từ triệu chứng.

**Hiện trạng.** [Appointment.js](medconnectmobile/screens/Appointment/Appointment.js) cho chọn ngày giờ thủ công. [appointmentBookingLogic.js](medconnectmobile/screens/Appointment/appointmentBookingLogic.js) xử lý danh sách bác sĩ theo chuyên khoa. Backend có `DoctorSchedule`, `find_matching_schedule()`, `validate_booking_request()` và `book_appointment()` nhưng chưa thấy API liệt kê slot trống. Hàm đặt lịch đang khóa User rồi Doctor trong transaction và kiểm tra trùng lịch của cả hai.

### Luồng demo

1. Bệnh nhân nhập “Tìm lịch Da liễu sáng cuối tuần này, sau 9 giờ”.
2. Backend trả các thẻ lịch thật gồm bác sĩ, chuyên khoa, ngày và giờ cụ thể. Nếu thiếu điều kiện cần thiết hoặc ngày mơ hồ, agent hỏi lại.
3. Người dùng đổi ý “Chỉ lấy thứ bảy thôi”, sau đó chọn “lịch thứ hai”. App đối chiếu với danh sách mới nhất và hiện thẻ xác nhận.
4. Người dùng bấm **Xác nhận đặt lịch**. App hiển thị appointment vừa tạo. Nếu người khác vừa đặt mất, app báo rõ và đưa ra slot khác để chọn lại.

### Phần A — Dịch vụ tìm giờ trống

Đề xuất `GET /appointments/availability/` nhận chuyên khoa, bác sĩ tùy chọn, khoảng ngày và giới hạn giờ. Chuẩn hóa thời gian theo múi giờ phòng khám, trả datetime có offset. Giới hạn khoảng tìm kiếm và số kết quả. UI đặt lịch truyền thống cũng có thể sử dụng endpoint này.

1. Lấy các ca đang hoạt động giao với khoảng cần tìm. Sinh slot theo `start_time`, `hours`, `duration` của từng ca. Loại giờ đã qua và slot kết thúc sau ca.
2. Truy vấn theo lô các lịch đang hoạt động có trạng thái `SCHEDULED` hoặc `PENDING` của bác sĩ liên quan và bệnh nhân hiện tại. Không query từng slot.
3. Loại slot giao với bất kỳ lịch bận nào theo quy tắc `busy.start < slot.end && busy.end > slot.start`. Hai khoảng sát nhau được phép. Loại slot trùng, sắp xếp theo giờ rồi bác sĩ để thứ tự ổn định.
4. Kết quả tìm kiếm chưa giữ chỗ. Khi xác nhận, gọi lại `book_appointment()` để kiểm tra dữ liệu mới nhất trong transaction.

**Điểm cần thống nhất** — Backend hiện kiểm tra lượt khám nằm trong ca, chưa bắt buộc giờ bắt đầu trùng lưới slot. Quyết định lưới chỉ dùng để gợi ý hay áp dụng cho cả đặt tay. Nếu thay quy tắc chung, cần kiểm tra tương thích với client và test cũ.

### Phần B — Hội thoại và xác nhận

| Thành phần đề xuất                                                 | Trách nhiệm                                                                                                            |
| ------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| `POST /booking-assistant/messages/`                                | Nhận text và conversation ID. Trả câu hỏi làm rõ, danh sách slot hoặc thẻ chờ xác nhận.                                |
| Tool `search_specialties`, `search_doctors`, `get_available_slots` | Đọc dữ liệu qua service có kiểm tra tham số và quyền.                                                                  |
| Tool `prepare_booking`                                             | Đối chiếu lựa chọn với danh sách gần nhất, tạo confirmation ID có hạn dùng gắn với user và slot. Chưa tạo appointment. |
| `POST /booking-assistant/confirmations/{id}/confirm/`              | Chỉ gọi từ thao tác xác nhận trên UI. Tạo lịch một lần và trả cùng appointment cho retry hợp lệ.                       |

Lưu tạm điều kiện tìm kiếm, danh sách slot theo thứ tự đã hiển thị và lựa chọn hiện tại trong Redis theo user và conversation, có TTL. Đổi điều kiện thì vô hiệu hóa lựa chọn cũ. Lưu kết quả xác nhận bền vững trong MySQL với khóa duy nhất, gắn việc đánh dấu đã dùng và tạo appointment trong cùng transaction. Xử lý retry sau khi mất response khác với trường hợp người khác chiếm slot.

Đề xuất bắt đầu bằng function calling trực tiếp. Chỉ thêm MCP adapter nếu muốn cùng bộ tool phục vụ client thứ hai. Dùng chung các service nghiệp vụ, giữ bước xác nhận ngoài quyền tự gọi của model.

### Nghiệm thu và đo lường

- Test sát biên ca, ca khác thời lượng, lịch trùng một phần, lịch hủy, bệnh nhân bận ở bác sĩ khác, đổi ngày giữa hội thoại, lựa chọn cũ, ID giả, hết TTL và xác nhận lặp.
- Mở rộng [test booking](medconnectapis/medconnectapp/tests/test_booking.py) và [test concurrency](medconnectapis/medconnectapp/tests/test_booking_concurrency.py). Hai bệnh nhân tranh cùng slot chỉ một người thành công. Không có thao tác xác nhận thì không tạo lịch.
- Benchmark query count và p95 của availability khi tăng số bác sĩ, số lịch và khoảng ngày. Đo riêng latency có LLM. Với hội thoại giả lập, cố định đồng hồ, timezone và dữ liệu lịch. Chấm theo tool arguments và trạng thái DB cuối cùng, kể cả tình huống kết quả đúng là hỏi lại hoặc không đặt.

**Cần chốt khi brainstorm** — Chat riêng hay ô tìm kiếm ngay trên màn hình đặt lịch? Có cần giữ chỗ tạm thời không? Đề xuất MVP không giữ chỗ. Có use case cụ thể nào cần MCP ngay đợt đầu?

## 3. Medical Record RAG

### Người dùng và phạm vi

Bệnh nhân hỏi về lịch sử của mình. Bác sĩ hỏi về những lần khám của bệnh nhân đang xem mà bác sĩ có quyền truy cập. Câu trả lời chỉ tổng hợp hồ sơ có căn cứ, dẫn về nguồn và nói rõ khi không đủ dữ liệu. Không đưa ra chẩn đoán, đề xuất điều trị hay mở rộng quyền xem bệnh sử.

**Hiện trạng.** Trong [AppointmentViewSet.get_queryset](medconnectapis/medconnectapp/views.py), bác sĩ thấy lịch mình phụ trách hoặc lịch của chính mình. Khi hỏi với vai trò bác sĩ, phải giới hạn thêm theo bệnh nhân đang xem. Chỉ lọc theo `patient_id` sẽ mở rộng quyền hiện tại. SQL dump [db_azure.sql](medconnectapis/db_azure.sql) tại mốc tham chiếu có 21 lịch hoàn thành của 11 bệnh nhân, tối đa 2 lần hoàn thành mỗi người. Đây là dữ liệu trong repo, chưa xác minh DB đang chạy.

### Luồng demo và lựa chọn cách truy xuất

| Câu hỏi                                                             | Cách xử lý dự kiến                                                     |
| ------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| “Tôi đã khám bao nhiêu lần trong năm nay?”                          | Đếm bằng ORM với khoảng ngày và trạng thái xác định.                   |
| “Đơn thuốc gần nhất của tôi gồm những gì?”                          | Truy vấn đơn và chi tiết theo thứ tự thời gian.                        |
| “Có lần nào tôi từng kể là hay thức giấc giữa đêm không?”           | Tìm theo từ khóa và ngữ nghĩa trong ghi chú đã duyệt.                  |
| “Trong 6 tháng qua, những lần tôi đề cập khó ngủ được kê thuốc gì?” | Lọc ngày, tìm lần khám liên quan rồi lấy đơn theo đúng appointment ID. |

App hiển thị câu trả lời kèm ngày khám và nút **Xem hồ sơ** trên từng nguồn. Nếu không thấy bằng chứng, trả lời “Không tìm thấy trong các hồ sơ bạn có quyền xem”. Không suy diễn rằng sự kiện chưa từng xảy ra.

### Thiết kế theo từng bước

1. **Baseline.** Đề xuất `POST /medical-history/questions/` nhận câu hỏi và ngữ cảnh lần khám khi cần. Backend xác định phạm vi được phép, ưu tiên hồ sơ đã hoàn thành. So sánh tìm kiếm từ khóa hiện có với đưa toàn bộ hồ sơ hợp lệ vào context khi dữ liệu ít.
2. **Truy xuất kết hợp.** Dùng ORM cho đếm, lọc theo ngày và quan hệ. Với văn bản tự do, so sánh keyword, embedding đa ngôn ngữ và kết hợp cả hai. Chỉ thêm reranker hoặc vector store riêng khi có kết quả đo ủng hộ.
3. **Nguồn dữ liệu.** Mỗi đơn vị tài liệu tương ứng một ghi chú đã duyệt hoặc kết luận xét nghiệm. Giữ số lượng, ngày, tên thuốc và giá trị xét nghiệm trong nguồn dữ liệu có cấu trúc. Không index chat thô, draft chưa duyệt hay chẩn đoán placeholder. Kiểm tra `diagnosis_id=1` vì model đang dùng mặc định này và dump ghi “Bệnh lạ”.
4. **Đồng bộ nếu có index.** Sau commit, Celery upsert theo loại nguồn, ID và phiên bản. Bỏ qua job cũ, xử lý sửa/xóa/ẩn và hỗ trợ rebuild index. Đính kèm appointment ID, bệnh nhân, thời gian, loại nguồn và phiên bản embedding.
5. **Phân quyền và trích dẫn.** Giới hạn phạm vi ngay khi truy xuất. Kiểm tra lại quyền, trạng thái và phiên bản nguồn ở MySQL trước khi gửi context cho LLM. Chỉ cho phép dẫn nguồn nằm trong tập đã kiểm tra. Khi mở nguồn, API vẫn kiểm tra quyền hiện tại.

### Nghiệm thu và đo lường

- Tạo bệnh sử giả lập có mốc thời gian, thuật ngữ đồng nghĩa, phủ định và các bệnh nhân có hồ sơ gần giống nhau. Chuẩn bị câu hỏi kèm đáp án và ID nguồn đúng, kể cả câu không có đáp án.
- So sánh các cách truy xuất ở nhiều mức lịch sử, ví dụ 2, 10 và 50 lần khám mỗi người. Đo Recall@5 cho câu tìm kiếm, độ đúng với câu đếm, độ chính xác trích dẫn, khả năng từ chối khi thiếu nguồn, token đầu vào và p95 end-to-end.
- Test riêng trường hợp đổi tài khoản, bác sĩ khác phụ trách, thu hồi quyền, nguồn bị ẩn và index chưa kịp cập nhật. Không chấp nhận dữ liệu ngoài phạm vi xuất hiện trong context, câu trả lời hoặc link nguồn.

**Cần chốt khi brainstorm** — Làm cho bệnh nhân trước hay bác sĩ trước? Định nghĩa thế nào là ghi chú đã duyệt cho dữ liệu cũ? Ở quy mô nào semantic retrieval cải thiện chất lượng hoặc chi phí đủ để vận hành thêm index?

## Kế hoạch xác minh và bàn giao cho thread sau

1. Chọn một lát cắt nhỏ cho đợt 1. Với Scribe, đi từ chat giả lập đến draft có nguồn trong DiagnosisModal. Với Agent, đi từ ca làm việc đến danh sách slot và xác nhận qua UI. Chốt các câu hỏi mở ảnh hưởng đến lát cắt đó trước khi tạo migration.
2. Viết test nghiệp vụ với provider giả lập, sau đó chạy đánh giá riêng với model thật trên dữ liệu giả lập. Ghi lại phiên bản dataset, model, prompt, cấu hình, baseline và kết quả có thể tái hiện. Không dùng số mục tiêu làm thành tích CV.
3. Quay thêm hai đoạn ngắn có thể ghép vào demo hiện tại. Agent đổi điều kiện, chọn và xác nhận lịch. Scribe phân biệt câu phủ định, mở tin nhắn gốc rồi để bác sĩ sửa và lưu. Khi làm RAG sau này, dùng hồ sơ đã duyệt làm nguồn cho một lần tra cứu tiếp theo.
4. Sau khi có kết quả, chọn hai bullet cho [CV SWE](../resume/swe_resume.tex) theo phần thực sự đã làm và đo được. Đường dẫn CV là repo bên cạnh trong workspace cá nhân.
