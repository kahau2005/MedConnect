from django.db import transaction
from django.db.models import F
from django.utils import timezone

from medconnectapp.models import (
    Appointment,
    Medicine,
    Prescription,
    PrescriptionDetail,
)

from .exceptions import (
    BusinessRuleError,
    InsufficientStockError,
    InvalidStateTransitionError,
)


def _assert_appointment_pending_in_db(appointment_id: int) -> None:
    if not Appointment.objects.filter(
        pk=appointment_id,
        active=True,
        status=Appointment.AppointmentStatus.PENDING,
    ).exists():
        raise InvalidStateTransitionError("Trạng thái lịch khám không hợp lệ")


@transaction.atomic
def create_prescription(*, appointment: Appointment) -> Prescription:
    locked_appointment = (
        Appointment.objects.select_for_update()
        .filter(pk=appointment.pk, active=True)
        .first()
    )
    if (
        not locked_appointment
        or locked_appointment.status != Appointment.AppointmentStatus.PENDING
    ):
        raise InvalidStateTransitionError("Trạng thái lịch khám không hợp lệ")
    return Prescription.objects.create(appointment=locked_appointment)


@transaction.atomic
def add_prescription_detail(
    *,
    prescription: Prescription,
    medicine: Medicine,
    quantity: int,
    dose: int,
    frequency: int,
    duration_day: int,
    instruction: str | None = None,
) -> PrescriptionDetail:
    _assert_appointment_pending_in_db(prescription.appointment_id)

    today = timezone.localdate()
    updated = Medicine.objects.filter(
        pk=medicine.pk,
        active=True,
        expired__gte=today,
        stock__gte=quantity,
    ).update(
        stock=F("stock") - quantity,
        updated_at=timezone.now(),
    )

    if updated == 0:
        current_med = Medicine.objects.filter(pk=medicine.pk, active=True).first()
        if not current_med:
            raise BusinessRuleError("Không tìm thấy thuốc")
        if current_med.expired < today:
            raise BusinessRuleError("Thuốc đã hết hạn sử dụng")
        raise InsufficientStockError("Không đủ số lượng tồn kho")

    return PrescriptionDetail.objects.create(
        prescription=prescription,
        medicine=medicine,
        unit_price=medicine.unit_price,
        quantity=quantity,
        dose=dose,
        frequency=frequency,
        duration_day=duration_day,
        instruction=instruction,
    )


@transaction.atomic
def remove_prescription_detail(*, detail: PrescriptionDetail) -> bool:
    _assert_appointment_pending_in_db(detail.prescription.appointment_id)

    updated = PrescriptionDetail.objects.filter(
        pk=detail.pk,
        active=True,
    ).update(active=False, updated_at=timezone.now())

    if updated == 0:
        return False

    Medicine.objects.filter(pk=detail.medicine_id).update(
        stock=F("stock") + detail.quantity,
        updated_at=timezone.now(),
    )
    detail.active = False
    return True
