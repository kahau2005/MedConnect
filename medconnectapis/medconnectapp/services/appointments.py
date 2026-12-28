from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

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

from .exceptions import BusinessRuleError, InvalidStateTransitionError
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
) -> Appointment:
    if actor.role == User.UserRole.PATIENT and (has_symptoms or has_diagnosis):
        raise BusinessRuleError("Bệnh nhân không có quyền cập nhật")

    expected_status = appointment.status
    update_values: dict = {"updated_at": timezone.now()}

    if new_status is not None:
        validated_status = validate_appointment_transition(
            expected_status,
            new_status,
            actor_role=actor.role,
        )
        update_values["status"] = validated_status

    if has_symptoms:
        update_values["symptoms"] = symptoms

    if has_diagnosis and diagnosis is not None:
        update_values["diagnosis"] = diagnosis

    # Optimistic concurrency: only apply if DB status still matches expected_status.
    updated = Appointment.objects.filter(
        pk=appointment.pk,
        active=True,
        status=expected_status,
    ).update(**update_values)

    if updated == 0:
        raise InvalidStateTransitionError("Trạng thái lịch khám đã thay đổi")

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
