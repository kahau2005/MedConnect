import logging
from datetime import timedelta

from celery import shared_task
from django.core.cache import cache
from django.db.models import Prefetch
from django.utils import timezone
from firebase_admin import messaging

from medconnectapp.models import Appointment, FCMDevice, Medicine, MedicineAlert, User
from medconnectapp.utils import extract_invalid_fcm_tokens, send_push_notification

logger = logging.getLogger(__name__)

_REMINDER_LOCK_TTL_SECONDS = 300
_REMINDER_SENT_TTL_SECONDS = 86400


def _send_and_cleanup_fcm(tokens, title, body, data=None):
    if not tokens:
        return None
    response = send_push_notification(
        tokens=tokens,
        title=title,
        body=body,
        data=data,
    )
    invalid_tokens = extract_invalid_fcm_tokens(tokens, response)
    if invalid_tokens:
        FCMDevice.objects.filter(token__in=invalid_tokens).update(active=False)
    return response


def _summarize_fcm_batch(batch_response) -> tuple[int, bool]:
    """Return (success_count, has_transient_failure) from an FCM BatchResponse."""
    if not batch_response:
        return 0, True

    responses = getattr(batch_response, "responses", None) or []
    success_count = 0
    has_transient_failure = False

    for resp in responses:
        if getattr(resp, "success", False):
            success_count += 1
        elif not isinstance(getattr(resp, "exception", None), messaging.UnregisteredError):
            has_transient_failure = True

    return success_count, has_transient_failure


@shared_task(
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def check_medicine_stock_and_expired():
    today = timezone.localdate()
    warning_expire_date = today + timedelta(days=15)
    warning_stock = 20

    low_stock_meds = list(
        Medicine.objects.filter(active=True, stock__lte=warning_stock)
    )
    low_stock_ids = [med.id for med in low_stock_meds]

    MedicineAlert.objects.filter(
        active=True,
        alert_type=MedicineAlert.AlertType.LOW_STOCK,
    ).exclude(medicine_id__in=low_stock_ids).update(active=False)

    for med in low_stock_meds:
        MedicineAlert.objects.update_or_create(
            medicine=med,
            alert_type=MedicineAlert.AlertType.LOW_STOCK,
            active=True,
            defaults={
                "message": f"Thuốc {med.name} sắp hết hàng. Còn lại {med.stock} {med.unit}"
            },
        )

    expiring_meds = list(
        Medicine.objects.filter(active=True, expired__lte=warning_expire_date)
    )
    expiring_ids = [med.id for med in expiring_meds]

    MedicineAlert.objects.filter(
        active=True,
        alert_type=MedicineAlert.AlertType.EXPIRING,
    ).exclude(medicine_id__in=expiring_ids).update(active=False)

    for med in expiring_meds:
        if med.expired < today:
            message = f"Thuốc {med.name} đã hết hạn từ {med.expired}"
        else:
            message = f"Thuốc {med.name} sắp hết hạn. Hạn đến {med.expired}"

        MedicineAlert.objects.update_or_create(
            medicine=med,
            alert_type=MedicineAlert.AlertType.EXPIRING,
            active=True,
            defaults={"message": message},
        )

    alert_count = MedicineAlert.objects.filter(active=True).count()

    if alert_count > 0:
        admin_tokens = list(
            FCMDevice.objects.filter(
                user__role=User.UserRole.ADMIN, active=True
            ).values_list("token", flat=True)
        )

        if admin_tokens:
            _send_and_cleanup_fcm(
                tokens=admin_tokens,
                title="Thông báo từ kho thuốc",
                body="Cảnh báo về thuốc sắp hết kho/hết hạn chưa được xử lý.",
                data={"type": "medicine_alert_summary"},
            )


@shared_task(
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def check_upcoming_appointment():
    now = timezone.now()
    today = timezone.localdate(now)
    window_end = now + timedelta(days=3)

    appointments = (
        Appointment.objects.select_related("user", "doctor__user")
        .prefetch_related(
            Prefetch(
                "user__fcm_devices",
                queryset=FCMDevice.objects.filter(active=True),
                to_attr="active_fcm_devices",
            )
        )
        .filter(
            active=True,
            status=Appointment.AppointmentStatus.SCHEDULED,
            start__gt=now,
            start__lte=window_end,
        )
    )

    failed_appointment_ids: list[int] = []

    for app in appointments:
        tokens = [
            device.token for device in getattr(app.user, "active_fcm_devices", ())
        ]
        if not tokens:
            continue

        day_tag = today.isoformat()
        sent_key = f"appointment_remind:sent:{app.id}:{day_tag}"
        lock_key = f"appointment_remind:lock:{app.id}:{day_tag}"

        if cache.get(sent_key):
            continue
        if not cache.add(lock_key, "sending", timeout=_REMINDER_LOCK_TTL_SECONDS):
            continue

        days_left = max((timezone.localtime(app.start).date() - today).days, 0)
        if days_left == 0:
            body = f"Bạn có lịch khám hôm nay với {app.doctor}"
        else:
            body = f"Bạn có lịch khám vào {days_left} ngày tới với {app.doctor}"

        try:
            response = _send_and_cleanup_fcm(
                tokens=tokens,
                title="Nhắc nhở lịch khám",
                body=body,
                data={"type": "appointment_remind", "appointment_id": str(app.id)},
            )
            success_count, has_transient_failure = _summarize_fcm_batch(response)
            if success_count > 0:
                cache.set(sent_key, "sent", timeout=_REMINDER_SENT_TTL_SECONDS)
            elif has_transient_failure:
                failed_appointment_ids.append(app.id)
        except Exception:
            logger.exception("Failed sending appointment reminder for appointment=%s", app.id)
            failed_appointment_ids.append(app.id)
        finally:
            cache.delete(lock_key)

    if failed_appointment_ids:
        raise RuntimeError(
            f"Transient FCM delivery failures for appointments: {failed_appointment_ids}"
        )
