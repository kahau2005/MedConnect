import logging
from decimal import Decimal

import requests
from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.utils import timezone

from medconnectapp import utils
from medconnectapp.models import (
    Appointment,
    AppointmentService,
    Payment,
    Prescription,
    PrescriptionDetail,
)

from .exceptions import (
    BusinessRuleError,
    InvalidStateTransitionError,
    PaymentGatewayError,
)
from .state_machine import (
    ensure_appointment_in_progress,
    validate_appointment_transition,
    validate_payment_transition,
)

logger = logging.getLogger(__name__)

_LINE_TOTAL_EXPR = ExpressionWrapper(
    F("quantity") * F("unit_price"),
    output_field=DecimalField(max_digits=14, decimal_places=2),
)


def calculate_appointment_total(appointment: Appointment) -> Decimal:
    service_total = AppointmentService.objects.filter(
        appointment=appointment,
        active=True,
    ).aggregate(total=Sum(_LINE_TOTAL_EXPR))["total"] or Decimal("0.00")

    prescription_total = PrescriptionDetail.objects.filter(
        prescription__appointment=appointment,
        prescription__active=True,
        active=True,
    ).aggregate(total=Sum(_LINE_TOTAL_EXPR))["total"] or Decimal("0.00")

    return service_total + prescription_total


@transaction.atomic
def checkout_appointment(*, appointment: Appointment) -> Payment:
    locked_appointment = (
        Appointment.objects.select_for_update()
        .filter(pk=appointment.pk, active=True)
        .first()
    )
    if not locked_appointment:
        raise BusinessRuleError("Không tìm thấy lịch khám")
    ensure_appointment_in_progress(locked_appointment)

    total_amount = calculate_appointment_total(locked_appointment)
    payment, created = Payment.objects.get_or_create(
        appointment=locked_appointment,
        defaults={"total_amount": total_amount},
    )
    if (
        not created
        and payment.status == Payment.PaymentStatus.PENDING
        and payment.total_amount != total_amount
    ):
        payment.total_amount = total_amount
        payment.save(update_fields=["total_amount", "updated_at"])
    return payment


def _mark_payment_paid(
    *,
    payment: Payment,
    zp_trans_id: str | None = None,
) -> Payment:
    expected_payment_status = payment.status
    validate_payment_transition(expected_payment_status, Payment.PaymentStatus.PAID)
    validate_appointment_transition(
        payment.appointment.status,
        Appointment.AppointmentStatus.COMPLETED,
        allow_system_complete=True,
    )

    now = timezone.now()
    pay_updates: dict = {
        "status": Payment.PaymentStatus.PAID,
        "paid_at": now,
        "updated_at": now,
    }
    if zp_trans_id is not None:
        pay_updates["zp_trans_id"] = zp_trans_id

    updated_payment = Payment.objects.filter(
        pk=payment.pk,
        status=expected_payment_status,
    ).update(**pay_updates)
    if updated_payment == 0:
        raise InvalidStateTransitionError("Trạng thái thanh toán đã thay đổi")

    updated_appointment = Appointment.objects.filter(
        pk=payment.appointment_id,
        active=True,
        status=Appointment.AppointmentStatus.PENDING,
    ).update(
        status=Appointment.AppointmentStatus.COMPLETED,
        updated_at=now,
    )
    if updated_appointment == 0:
        raise InvalidStateTransitionError("Trạng thái lịch khám đã thay đổi")

    Prescription.objects.filter(
        appointment_id=payment.appointment_id,
        active=True,
    ).update(status=Prescription.PrescriptionStatus.PAID, updated_at=now)

    payment.refresh_from_db()
    payment.appointment.refresh_from_db()
    return payment


def initiate_zalopay_payment(*, payment: Payment) -> dict | None:
    validate_payment_transition(payment.status, Payment.PaymentStatus.PAID)

    if payment.total_amount == 0:
        with transaction.atomic():
            locked_payment = (
                Payment.objects.select_for_update()
                .select_related("appointment")
                .get(pk=payment.pk)
            )
            if locked_payment.status == Payment.PaymentStatus.PAID:
                return None
            _mark_payment_paid(payment=locked_payment)
        return None

    description = f"Thanh toán lịch khám #{payment.appointment_id}"
    try:
        res = utils.create_order(
            order_id=payment.id,
            amount=int(payment.total_amount),
            description=description,
        )
    except requests.RequestException as exc:
        logger.exception("Failed to create ZaloPay order for payment %s", payment.id)
        raise PaymentGatewayError() from exc

    if res.get("return_code") != 1:
        logger.error(
            "ZaloPay rejected order creation for payment %s: %s",
            payment.id,
            res,
        )
        raise PaymentGatewayError(
            res.get("return_message", "Có lỗi lúc tạo đơn thanh toán")
        )

    payment.app_trans_id = res.get("app_trans_id")
    payment.save(update_fields=["app_trans_id", "updated_at"])
    return res


@transaction.atomic
def process_zalopay_callback(*, raw_payload: dict) -> Payment:
    valid, data = utils.verify_callback(raw_payload)
    if not valid:
        raise BusinessRuleError("Xác thực callback thất bại")

    app_trans_id = data.get("app_trans_id")
    zp_trans_id = data.get("zp_trans_id")
    callback_amount = data.get("amount")

    if not app_trans_id:
        raise BusinessRuleError("Thiếu app_trans_id trong callback")

    try:
        payment = (
            Payment.objects.select_for_update()
            .select_related("appointment")
            .get(app_trans_id=app_trans_id)
        )
    except Payment.DoesNotExist as exc:
        raise BusinessRuleError("Không tìm thấy giao dịch thanh toán") from exc

    if payment.status == Payment.PaymentStatus.PAID:
        return payment

    if callback_amount is None or int(callback_amount) != int(payment.total_amount):
        logger.warning(
            "ZaloPay amount mismatch for app_trans_id=%s: expected=%s got=%s",
            app_trans_id,
            payment.total_amount,
            callback_amount,
        )
        raise BusinessRuleError("Số tiền thanh toán không khớp")

    return _mark_payment_paid(
        payment=payment,
        zp_trans_id=str(zp_trans_id) if zp_trans_id is not None else None,
    )
