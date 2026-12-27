from medconnectapp.models import Appointment, Payment, Prescription, User

from .exceptions import InvalidStateTransitionError

APPOINTMENT_TRANSITIONS: dict[str, set[str]] = {
    Appointment.AppointmentStatus.SCHEDULED: {
        Appointment.AppointmentStatus.PENDING,
        Appointment.AppointmentStatus.CANCELED,
    },
    Appointment.AppointmentStatus.PENDING: {
        Appointment.AppointmentStatus.COMPLETED,
    },
    Appointment.AppointmentStatus.COMPLETED: set(),
    Appointment.AppointmentStatus.CANCELED: set(),
}

PAYMENT_TRANSITIONS: dict[str, set[str]] = {
    Payment.PaymentStatus.PENDING: {
        Payment.PaymentStatus.PAID,
        Payment.PaymentStatus.FAILED,
    },
    Payment.PaymentStatus.FAILED: {
        Payment.PaymentStatus.PENDING,
        Payment.PaymentStatus.PAID,
    },
    Payment.PaymentStatus.PAID: set(),
}

PRESCRIPTION_TRANSITIONS: dict[str, set[str]] = {
    Prescription.PrescriptionStatus.PENDING: {
        Prescription.PrescriptionStatus.PAID,
    },
    Prescription.PrescriptionStatus.PAID: {
        Prescription.PrescriptionStatus.DISPENSED,
    },
    Prescription.PrescriptionStatus.DISPENSED: set(),
}


def validate_appointment_transition(
    current_status: str,
    new_status: str,
    *,
    actor_role: str | None = None,
    allow_system_complete: bool = False,
) -> str:
    if (
        new_status == Appointment.AppointmentStatus.COMPLETED
        and not allow_system_complete
    ):
        raise InvalidStateTransitionError("Không được tự ý hoàn thành lịch khám")

    if actor_role == User.UserRole.PATIENT:
        if new_status != Appointment.AppointmentStatus.CANCELED:
            raise InvalidStateTransitionError("Bệnh nhân chỉ có quyền hủy lịch khám")
        if current_status != Appointment.AppointmentStatus.SCHEDULED:
            raise InvalidStateTransitionError(
                "Chỉ có thể hủy lịch khám ở trạng thái đã đặt"
            )
        return new_status

    if new_status == current_status:
        return new_status

    allowed = APPOINTMENT_TRANSITIONS.get(current_status, set())
    if new_status not in allowed:
        raise InvalidStateTransitionError("Trạng thái lịch khám không hợp lệ")
    return new_status


def ensure_appointment_in_progress(appointment: Appointment) -> None:
    if appointment.status != Appointment.AppointmentStatus.PENDING:
        raise InvalidStateTransitionError("Trạng thái lịch khám không hợp lệ")


def validate_payment_transition(current_status: str, new_status: str) -> str:
    if current_status == Payment.PaymentStatus.PAID:
        raise InvalidStateTransitionError("Hóa đơn đã được thanh toán")

    allowed = PAYMENT_TRANSITIONS.get(current_status, set())
    if new_status not in allowed:
        raise InvalidStateTransitionError("Trạng thái thanh toán không hợp lệ")
    return new_status


def validate_prescription_transition(current_status: str, new_status: str) -> str:
    allowed = PRESCRIPTION_TRANSITIONS.get(current_status, set())
    if new_status not in allowed:
        raise InvalidStateTransitionError("Trạng thái đơn thuốc không hợp lệ")
    return new_status
