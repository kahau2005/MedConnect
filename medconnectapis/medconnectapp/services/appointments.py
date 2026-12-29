from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from medconnectapp.models import (
    Appointment,
    AppointmentService,
    Disease,
    Doctor,
    DoctorSchedule,
    Review,
    Service,
    TestResult,
    User,
)
from medical_scribe import services as scribe_service

from .exceptions import BusinessRuleError, ConflictError, InvalidStateTransitionError
from .state_machine import (
    validate_appointment_transition,
)

ACTIVE_APPOINTMENT_STATUSES = (
    Appointment.AppointmentStatus.SCHEDULED,
    Appointment.AppointmentStatus.PENDING,
)


def _lock_appointment_in_status(appointment_id: int, expected_status: str) -> Appointment:
    try:
        appointment = Appointment.objects.select_for_update().get(
            pk=appointment_id,
            active=True,
        )
    except Appointment.DoesNotExist as exc:
        raise BusinessRuleError("Không tìm thấy lịch khám") from exc

    if appointment.status != expected_status:
        raise InvalidStateTransitionError("Trạng thái lịch khám không hợp lệ")
    return appointment


def find_matching_schedule(doctor: Doctor, start: datetime) -> DoctorSchedule | None:
    candidate_schedules = DoctorSchedule.objects.filter(
        doctor=doctor,
        active=True,
        start_time__lte=start,
        start_time__gte=start - timedelta(hours=24),
    )
    for schedule in candidate_schedules:
        shift_end = schedule.start_time + timedelta(hours=schedule.hours)
        slot_end = start + timedelta(minutes=schedule.duration)
        if schedule.start_time <= start and slot_end <= shift_end:
            return schedule
    return None


def validate_booking_request(*, patient: User, doctor: Doctor, start: datetime) -> int:
    if patient.role == User.UserRole.PATIENT and not hasattr(
        patient, "patient_profile"
    ):
        raise BusinessRuleError("Thiếu hồ sơ bệnh nhân")

    if doctor.user_id == patient.id:
        raise BusinessRuleError("Bác sĩ không thể tự đặt lịch khám với chính mình")

    if start <= timezone.now():
        raise BusinessRuleError("Đặt lịch khám trong quá khứ")

    schedule = find_matching_schedule(doctor, start)
    if not schedule:
        raise BusinessRuleError("Bác sĩ không làm việc vào khung giờ này")
    return schedule.duration


@transaction.atomic
def book_appointment(
    *,
    patient: User,
    doctor: Doctor,
    start: datetime,
    reason: str | None = None,
) -> Appointment:
    # Lock in a fixed table order (User -> Doctor) to prevent deadlocks while
    # serializing concurrent bookings for both the same patient and same doctor.
    locked_patient = User.objects.select_for_update().get(pk=patient.pk)
    locked_doctor = Doctor.objects.select_for_update().get(pk=doctor.pk)

    duration = validate_booking_request(
        patient=locked_patient,
        doctor=locked_doctor,
        start=start,
    )
    new_end = start + timedelta(minutes=duration)

    if Appointment.objects.filter(
        active=True,
        doctor=locked_doctor,
        status__in=ACTIVE_APPOINTMENT_STATUSES,
        start__lt=new_end,
        end__gt=start,
    ).exists():
        raise BusinessRuleError("Thời gian đặt trùng với lịch khám khác")

    if Appointment.objects.filter(
        active=True,
        user=locked_patient,
        status__in=ACTIVE_APPOINTMENT_STATUSES,
        start__lt=new_end,
        end__gt=start,
    ).exists():
        raise BusinessRuleError("Bạn đã có lịch khám khác trong khung giờ này")

    return Appointment.objects.create(
        user=locked_patient,
        doctor=locked_doctor,
        start=start,
        end=new_end,
        reason=reason,
    )


def update_appointment(
    *,
    appointment: Appointment,
    actor: User,
    new_status: str | None = None,
    symptoms: str | None = None,
    diagnosis: Disease | None = None,
    has_symptoms: bool = False,
    has_diagnosis: bool = False,
    expected_updated_at: datetime | None = None,
    draft_id: int | None = None,
    selected_item_ids: list[str] | None = None,
    accept_new_messages: bool = False,
) -> Appointment:
    has_draft = draft_id is not None
    if has_draft != (selected_item_ids is not None):
        raise BusinessRuleError("draft_id và selected_item_ids phải được gửi cùng nhau")

    is_clinical_update = has_symptoms or has_diagnosis or has_draft
    if is_clinical_update:
        if not has_draft and actor.role == User.UserRole.PATIENT:
            raise BusinessRuleError("Bệnh nhân không có quyền cập nhật")
        if (
            not actor.is_active
            or actor.role != User.UserRole.DOCTOR
            or appointment.doctor_id != actor.id
            or (has_draft and actor.is_superuser)
        ):
            raise PermissionDenied(
                "Chỉ bác sĩ phụ trách mới có quyền cập nhật hồ sơ khám."
            )
        if appointment.status != Appointment.AppointmentStatus.PENDING:
            raise InvalidStateTransitionError(
                "Chỉ có thể cập nhật triệu chứng hoặc chẩn đoán khi lịch khám đang diễn ra"
            )
        if has_draft and (not has_symptoms or not (symptoms or "").strip()):
            raise BusinessRuleError(
                "Lưu từ bản nháp phải gửi kèm triệu chứng không rỗng"
            )
        if expected_updated_at is None:
            raise BusinessRuleError("Thiếu phiên bản updated_at của lịch khám")

    expected_status = appointment.status
    update_values: dict = {}
    if new_status is not None:
        update_values["status"] = validate_appointment_transition(
            expected_status,
            new_status,
            actor_role=actor.role,
        )
    if has_symptoms:
        update_values["symptoms"] = symptoms
    if has_diagnosis and diagnosis is not None:
        update_values["diagnosis"] = diagnosis

    prepared_selection: tuple[list[str], list[str]] | None = None
    if draft_id is not None and selected_item_ids is not None:
        # Recheck all cited sources outside DB locks so deletion redaction persists
        # even if the save is rejected.
        prepared_selection = scribe_service.prepare_draft_approval(
            actor,
            appointment,
            draft_id=draft_id,
            selected_item_ids=selected_item_ids,
            accept_new_messages=accept_new_messages,
        )

    now = max(timezone.now(), appointment.updated_at + timedelta(microseconds=1))
    update_values["updated_at"] = now

    filters: dict = {
        "pk": appointment.pk,
        "active": True,
        "status": expected_status,
    }
    if is_clinical_update:
        filters["doctor_id"] = actor.id
    if expected_updated_at is not None:
        filters["updated_at"] = expected_updated_at

    with transaction.atomic():
        # Conditional write acquires the Appointment row lock first (Appointment -> Draft).
        updated = Appointment.objects.filter(**filters).update(**update_values)
        if updated == 0:
            current = Appointment.objects.filter(pk=appointment.pk, active=True).first()
            if (
                is_clinical_update
                and current is not None
                and current.doctor_id != actor.id
            ):
                raise PermissionDenied("Bạn không phải bác sĩ phụ trách lịch khám này.")
            if (
                expected_updated_at is not None
                and current is not None
                and current.status == expected_status
            ):
                raise ConflictError(
                    "Hồ sơ lịch khám đã được cập nhật ở nơi khác. Vui lòng tải lại.",
                    code="version_conflict",
                )
            raise InvalidStateTransitionError("Trạng thái lịch khám đã thay đổi")

        if (
            draft_id is not None
            and prepared_selection is not None
            and symptoms is not None
        ):
            selected, deselected = prepared_selection
            scribe_service.approve_draft_locked(
                appointment_id=appointment.pk,
                actor=actor,
                draft_id=draft_id,
                selected_item_ids=selected,
                deselected_item_ids=deselected,
                saved_symptoms=symptoms,
                now=now,
            )

    appointment.refresh_from_db()
    return appointment


@transaction.atomic
def add_appointment_service(
    *,
    appointment: Appointment,
    service: Service,
    quantity: int,
) -> AppointmentService:
    locked_appointment = _lock_appointment_in_status(
        appointment.pk, Appointment.AppointmentStatus.PENDING
    )
    return AppointmentService.objects.create(
        appointment=locked_appointment,
        service=service,
        quantity=quantity,
        unit_price=service.price,
    )


@transaction.atomic
def update_appointment_service(
    *,
    appointment_service: AppointmentService,
    service: Service | None = None,
    quantity: int | None = None,
    active: bool | None = None,
) -> AppointmentService:
    _lock_appointment_in_status(
        appointment_service.appointment_id, Appointment.AppointmentStatus.PENDING
    )

    resolved_service = service if service is not None else appointment_service.service
    appointment_service.service = resolved_service
    appointment_service.unit_price = resolved_service.price
    if quantity is not None:
        appointment_service.quantity = quantity
    if active is not None:
        appointment_service.active = active

    appointment_service.save(
        update_fields=["service", "quantity", "unit_price", "active", "updated_at"]
    )
    return appointment_service


@transaction.atomic
def create_test_result(
    *,
    appointment_service: AppointmentService,
    tested_by: Doctor,
    result_type: str = TestResult.ResultType.OTHER,
    result_data=None,
    conclusion: str | None = None,
) -> TestResult:
    _lock_appointment_in_status(
        appointment_service.appointment_id, Appointment.AppointmentStatus.PENDING
    )
    if TestResult.objects.filter(appointment_service=appointment_service).exists():
        raise BusinessRuleError("Dịch vụ này đã có kết quả xét nghiệm")

    return TestResult.objects.create(
        appointment_service=appointment_service,
        tested_by=tested_by,
        result_type=result_type,
        result_data=result_data,
        conclusion=conclusion,
    )


@transaction.atomic
def create_review(
    *,
    appointment: Appointment,
    rating: int,
    comment: str | None = None,
) -> Review:
    locked_appointment = _lock_appointment_in_status(
        appointment.pk, Appointment.AppointmentStatus.COMPLETED
    )
    if Review.objects.filter(appointment=locked_appointment).exists():
        raise BusinessRuleError("Lịch khám này đã được đánh giá")

    return Review.objects.create(
        appointment=locked_appointment,
        rating=rating,
        comment=comment,
    )
