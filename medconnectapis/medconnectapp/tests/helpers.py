from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import hmac
import json
import threading
import unittest
from zoneinfo import ZoneInfo

from django.db import connection, connections
from django.utils import timezone

from medconnectapp.models import (
    Appointment,
    Disease,
    Doctor,
    DoctorSchedule,
    Medicine,
    MedicineCategory,
    PatientProfile,
    Service,
    Specialty,
    User,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

DUMMY_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.dummy.DummyCache",
    }
}

TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}


def requires_real_row_locking(test_item):
    """Skip real concurrency tests when the DB backend lacks real row locking."""
    if connection.vendor == "sqlite" or not connection.features.has_select_for_update:
        return unittest.skip(
            f"Database backend '{connection.vendor}' does not support real "
            "row-level select_for_update() locking."
        )(test_item)
    return test_item


def future_vn_datetime(
    days_ahead: int = 10, hour: int = 9, minute: int = 0
) -> datetime:
    """Return a timezone-aware future datetime in Vietnam business timezone."""
    target_date = timezone.localdate() + timedelta(days=days_ahead)
    return datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        hour,
        minute,
        tzinfo=VN_TZ,
    )


def ensure_default_lookup_rows():
    """Ensure rows with PK=1 exist for ForeignKeys with default=1."""
    disease, _ = Disease.objects.get_or_create(id=1, defaults={"name": "Cảm cúm"})
    med_category, _ = MedicineCategory.objects.get_or_create(
        id=1, defaults={"name": "Thuốc cơ bản"}
    )
    return disease, med_category


def create_user(
    *,
    username: str,
    role: str = User.UserRole.PATIENT,
    phone: str = "0901234567",
    first_name: str = "Test",
    last_name: str = "User",
    email: str | None = None,
    password: str = "StrongPassword123!",
    is_superuser: bool = False,
    with_patient_profile: bool = False,
) -> User:
    email = email or f"{username}@example.com"
    if is_superuser:
        user = User.objects.create_superuser(
            username=username,
            password=password,
            email=email,
            phone=phone,
            first_name=first_name,
            last_name=last_name,
            role=role,
        )
    else:
        user = User.objects.create_user(
            username=username,
            password=password,
            email=email,
            phone=phone,
            first_name=first_name,
            last_name=last_name,
            role=role,
        )
    if with_patient_profile:
        PatientProfile.objects.create(
            user=user,
            gender=PatientProfile.Gender.MALE,
            dob=date(1995, 6, 15),
            weight=65.0,
            height=170,
        )
    return user


def create_doctor(
    *,
    username: str,
    specialty: Specialty | None = None,
    phone: str = "0909999999",
    first_name: str = "Doctor",
    last_name: str = "Test",
) -> Doctor:
    if specialty is None:
        specialty, _ = Specialty.objects.get_or_create(name="Nội tổng quát")
    user = create_user(
        username=username,
        role=User.UserRole.DOCTOR,
        phone=phone,
        first_name=first_name,
        last_name=last_name,
    )
    return Doctor.objects.create(user=user, specialty=specialty)


def create_schedule(
    *,
    doctor: Doctor,
    start_time: datetime,
    hours: int = 8,
    duration: int = 30,
    active: bool = True,
) -> DoctorSchedule:
    return DoctorSchedule.objects.create(
        doctor=doctor,
        start_time=start_time,
        hours=hours,
        duration=duration,
        active=active,
    )


def create_appointment(
    *,
    patient: User,
    doctor: Doctor,
    start: datetime | None = None,
    duration_minutes: int = 30,
    status: str = Appointment.AppointmentStatus.SCHEDULED,
    active: bool = True,
    reason: str = "Khám bệnh",
    symptoms: str | None = None,
    diagnosis: Disease | None = None,
) -> Appointment:
    disease, _ = ensure_default_lookup_rows()
    start = start or future_vn_datetime(days_ahead=10, hour=9, minute=0)
    return Appointment.objects.create(
        user=patient,
        doctor=doctor,
        start=start,
        end=start + timedelta(minutes=duration_minutes),
        status=status,
        active=active,
        reason=reason,
        symptoms=symptoms,
        diagnosis=diagnosis or disease,
    )


def create_medicine(
    *,
    name: str = "Paracetamol 500mg",
    stock: int = 50,
    unit_price: Decimal = Decimal("15000.00"),
    unit: str = "viên",
    expired: date | None = None,
    active: bool = True,
    category: MedicineCategory | None = None,
) -> Medicine:
    _, default_cat = ensure_default_lookup_rows()
    return Medicine.objects.create(
        name=name,
        category=category or default_cat,
        stock=stock,
        unit_price=unit_price,
        unit=unit,
        expired=expired or (timezone.localdate() + timedelta(days=180)),
        active=active,
    )


def create_service(
    *,
    name: str = "Khám tổng quát",
    price: Decimal = Decimal("150000.00"),
    active: bool = True,
) -> Service:
    return Service.objects.create(
        name=name,
        price=price,
        active=active,
    )


def build_zalopay_callback_payload(
    *, data_dict: dict, key2: str
) -> dict[str, str]:
    data_str = json.dumps(data_dict, separators=(",", ":"))
    mac = hmac.new(
        key2.encode("utf-8"),
        data_str.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return {"data": data_str, "mac": mac}


def run_concurrently(callables: list, *, timeout: float = 15.0):
    """Run callables concurrently using a Barrier and isolated DB connections.

    Each worker returns ``(True, result)`` on success or ``(False, exc)`` on
    exception. Connections opened by worker threads are always closed before
    returning so test database teardown never hangs.
    """
    barrier = threading.Barrier(len(callables), timeout=timeout)

    def _worker(fn):
        connections.close_all()
        try:
            barrier.wait(timeout=timeout)
            return True, fn()
        except Exception as exc:  # noqa: BLE001 - caller classifies business vs DB errors
            return False, exc
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(callables)) as executor:
        futures = [executor.submit(_worker, fn) for fn in callables]
        return [f.result(timeout=timeout) for f in futures]
