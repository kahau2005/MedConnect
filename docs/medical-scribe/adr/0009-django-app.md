# Tách Medical Scribe thành Django app với pipeline Python độc lập

Lưu hồ sơ, lựa chọn của bác sĩ và trạng thái duyệt phải cùng thành công hoặc cùng rollback. Một Django app riêng dùng chung ORM, quyền, Admin và Celery giúp giữ ranh giới transaction này trong backend hiện tại. Tách thêm dịch vụ FastAPI lúc này sẽ tăng chi phí triển khai và giao tiếp giữa dịch vụ khi phần inference đã được Gemini vận hành.

Để pipeline dễ đọc và có thể benchmark độc lập, dùng type hints, kiểu dữ liệu Pydantic và truyền dependency tường minh. Giữ Django ORM, DRF và Celery ngoài phần xử lý AI.
