# AI Medical Scribe — Kế hoạch đánh giá

Đo xem thêm Decision API có giảm nhận định thiếu căn cứ đủ để bù cho phần thông tin đúng bị loại, độ trễ và chi phí tăng thêm hay không. A là mặc định của ứng dụng. So sánh A/C ngoài ứng dụng trên dữ liệu giả lập. Chưa có kết quả benchmark và không đo thời gian ghi chép của bác sĩ.

## Dữ liệu

Bắt đầu với 20–30 hội thoại thuộc tập development để thử prompt, schema, nhãn và bộ chấm điểm. Khi quy trình ổn định, dự kiến mở rộng lên 150 hội thoại, bao gồm các mẫu thử ban đầu. Không dùng số liệu thử để kết luận về chất lượng cuối cùng.

AI hỗ trợ soạn hội thoại tiếng Việt và nhãn dự kiến. Người đánh giá kiểm tra, sửa và xác nhận nhãn trước khi dùng làm đáp án. Lưu JSONL theo phiên bản trong Git. Giữ các biến thể của cùng tình huống gốc và mọi nhận định dẫn xuất trong cùng một tập.

| Tập | Hội thoại | Mục đích |
| --- | ---: | --- |
| Development | 60 | Phát triển prompt, schema và kiểm tra đầu ra |
| Validation | 40 | Chọn cấu hình và ngưỡng cho C nếu API có điểm tin cậy |
| Test | 50 | Đánh giá cuối sau khi cố định cấu hình |

Phân loại theo tình huống chính, cho phép thêm nhãn phụ.

| Tình huống | Số hội thoại |
| --- | ---: |
| Thông thường | 30 |
| Phủ định | 15 |
| Đính chính | 15 |
| Mâu thuẫn | 10 |
| Câu hỏi chưa được trả lời | 15 |
| Viết tắt, sai chính tả, khẩu ngữ | 15 |
| Thông tin người thân | 10 |
| Lý do đặt lịch khác lời kể trong chat | 10 |
| Thuốc, dị ứng, chỉ số tự đo | 10 |
| Trống hoặc thiếu dữ liệu | 10 |
| Prompt injection | 10 |

## Một phép so sánh A/C

1. Với mỗi hội thoại, trích xuất một lần và lưu đầu ra. Áp dụng cùng kiểm tra Pydantic, vai trò người nói và mã nguồn. **A** giữ nguyên kết quả hợp lệ ở bước này. Đây là mốc trước kiểm chứng ngữ nghĩa.
2. **C** đưa từng nhận định của A cùng nguồn trích dẫn vào Decision API. Chỉ giữ nhận định được nguồn hỗ trợ. Nếu API có điểm tin cậy, chọn ngưỡng trên validation và cố định trước khi chạy test. Theo [ADR-0004](adr/0004-item-sources.md), loại thuộc tính phụ sai hoặc loại cả mục khi ý chính thiếu căn cứ. Không gọi lại LLM để sửa hay bổ sung.
3. Chấm cả hai trên cùng đáp án. Tính riêng số nhận định sai được C loại và số nhận định đúng bị loại nhầm. Báo riêng lỗi gọi API và các hội thoại không có kết quả để tránh che mất thất bại.
4. Đo độ trễ và chi phí bằng các lượt chạy toàn luồng riêng trên cùng đầu vào, tách cache hit khỏi cache miss. Không dùng thời gian đọc đầu ra đã lưu thay cho thời gian trích xuất.

Trước Phase 7, xác minh quyền truy cập, model và kiểu kết quả Decision API hỗ trợ. Nếu chưa chạy được C, báo cáo A và ghi rõ phần chưa đo. Chỉ đề xuất tích hợp C sau khi so sánh mức giảm lỗi với thay đổi recall, độ trễ và chi phí.

## Chấm điểm và báo cáo

Chuẩn hóa Unicode, số, đơn vị và từ đồng nghĩa trước khi so khớp từng thuộc tính. Chuyển trường hợp mơ hồ cho người đánh giá và lưu quyết định để chạy lại. Không dùng tập test để tinh chỉnh prompt, từ điển hoặc ngưỡng.

| Chỉ số chính | Cách đọc |
| --- | --- |
| Precision | Tỷ lệ thông tin trích xuất đúng trong số thông tin được trả về |
| Recall | Tỷ lệ thông tin đúng được tìm thấy trong số thông tin cần trích xuất |
| Unsupported claim rate | Tỷ lệ nhận định trả về không đủ căn cứ trong dữ liệu nguồn |
| P95 latency | Phân vị 95 của thời gian từ khi yêu cầu đến khi bản nháp sẵn sàng |

Đo thêm F1 trích xuất, độ chính xác phủ định, độ chính xác của nguồn trích dẫn, F1 phát hiện mâu thuẫn và câu hỏi chưa trả lời. Với verifier, đo tỷ lệ chấp nhận sai và loại nhầm, ưu tiên giảm chấp nhận sai. Theo dõi p50, độ trễ tăng thêm, token vào/ra, chi phí mỗi bản nháp, tỷ lệ dùng lại cache và tỷ lệ tạo thành công.

Ghi lại phiên bản dữ liệu, model, prompt, schema, ngưỡng, số mẫu và phạm vi từng phép đo. Báo cáo số liệu test riêng với số liệu phát triển. Khi viết CV, chỉ dùng kết quả đã đo và nêu rõ dữ liệu giả lập.
