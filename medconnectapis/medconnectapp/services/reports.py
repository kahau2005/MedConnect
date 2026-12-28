from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.db.models import (
    Avg,
    Case,
    CharField,
    Count,
    DecimalField,
    ExpressionWrapper,
    F,
    Q,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce, Round, TruncDay, TruncMonth
from django.utils import timezone

from medconnectapp.models import (
    Appointment,
    AppointmentService,
    Doctor,
    Medicine,
    MedicineAlert,
    PatientProfile,
    Payment,
    PrescriptionDetail,
)

from .datetime_utils import (
    apply_datetime_range,
    build_sargable_bounds,
    parse_date_param,
    parse_date_range,
)
from .exceptions import BusinessRuleError

__all__ = [
    "build_sargable_bounds",
    "get_clinical_report",
    "get_doctor_performance_report",
    "get_overview_report",
    "get_patient_demographics_report",
    "get_pharmacy_report",
    "get_revenue_report",
    "parse_date_param",
    "parse_date_range",
]

_MONEY_FIELD = DecimalField(max_digits=14, decimal_places=2)
_LINE_TOTAL_EXPR = ExpressionWrapper(
    F("quantity") * F("unit_price"),
    output_field=_MONEY_FIELD,
)
_STOCK_VALUE_EXPR = ExpressionWrapper(
    F("stock") * F("unit_price"),
    output_field=_MONEY_FIELD,
)
_AGE_GROUP_ORDER = ("Trẻ em", "Thanh niên", "Trung niên", "Cao tuổi")


def _years_ago(reference: date, years: int) -> date:
    try:
        return reference.replace(year=reference.year - years)
    except ValueError:
        return reference.replace(year=reference.year - years, month=2, day=28)


def _pct(numerator: int, denominator: int) -> float:
    if not denominator:
        return 0.0
    return round((numerator / denominator) * 100, 2)


def _database_supports_named_timezones() -> bool:
    if connection.vendor == "mysql":
        return bool(connection.features.has_zoneinfo_database)
    return True


def _aggregate_revenue_series_in_python(
    payment_qs,
    *,
    granularity: str,
    fmt: str,
) -> list[dict]:
    buckets: dict[tuple[int, int, int], list] = defaultdict(
        lambda: [Decimal("0.00"), 0]
    )
    for paid_at, amount in payment_qs.values_list("paid_at", "total_amount").iterator(
        chunk_size=1000
    ):
        if paid_at is None:
            continue
        local_dt = timezone.localtime(paid_at)
        key = (
            (local_dt.year, local_dt.month, local_dt.day)
            if granularity == "day"
            else (local_dt.year, local_dt.month, 1)
        )
        buckets[key][0] += amount or Decimal("0.00")
        buckets[key][1] += 1

    return [
        {
            "period": date(*key).strftime(fmt),
            "total_revenue": float(total),
            "transactions": count,
        }
        for key, (total, count) in sorted(buckets.items())
    ]


def _build_revenue_series(payment_qs, *, granularity: str) -> list[dict]:
    fmt = "%Y-%m-%d" if granularity == "day" else "%m/%Y"

    if not _database_supports_named_timezones():
        return _aggregate_revenue_series_in_python(
            payment_qs, granularity=granularity, fmt=fmt
        )

    trunc_fn = TruncDay("paid_at") if granularity == "day" else TruncMonth("paid_at")
    sql_rows = (
        payment_qs.annotate(period=trunc_fn)
        .values("period")
        .annotate(
            total_revenue=Coalesce(Sum("total_amount"), Decimal("0.00")),
            transactions=Count("id"),
        )
        .order_by("period")
    )
    return [
        {
            "period": row["period"].strftime(fmt),
            "total_revenue": float(row["total_revenue"] or 0),
            "transactions": row["transactions"],
        }
        for row in sql_rows
        if row["period"] is not None
    ]


def get_overview_report(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
) -> dict:
    start_dt, end_dt = build_sargable_bounds(from_date, to_date)

    appt_qs = Appointment.objects.filter(active=True)
    if start_dt is not None or end_dt is not None:
        # Enumerate statuses to allow range scans on the (active, status, start) composite index.
        appt_qs = appt_qs.filter(status__in=Appointment.AppointmentStatus.values)
    appt_qs = apply_datetime_range(appt_qs, "start", start_dt, end_dt)
    appt_stats = appt_qs.aggregate(
        total=Count("id"),
        scheduled=Count(
            "id", filter=Q(status=Appointment.AppointmentStatus.SCHEDULED)
        ),
        pending=Count("id", filter=Q(status=Appointment.AppointmentStatus.PENDING)),
        completed=Count(
            "id", filter=Q(status=Appointment.AppointmentStatus.COMPLETED)
        ),
        canceled=Count("id", filter=Q(status=Appointment.AppointmentStatus.CANCELED)),
        unique_patients=Count("user_id", distinct=True),
    )

    payment_qs = apply_datetime_range(
        Payment.objects.filter(active=True, status=Payment.PaymentStatus.PAID),
        "paid_at",
        start_dt,
        end_dt,
    )
    payment_stats = payment_qs.aggregate(
        paid_transactions=Count("id"),
        total_revenue=Coalesce(Sum("total_amount"), Decimal("0.00")),
    )

    alert_stats = MedicineAlert.objects.filter(active=True).aggregate(
        low_stock_alerts=Count(
            "id", filter=Q(alert_type=MedicineAlert.AlertType.LOW_STOCK)
        ),
        expiring_alerts=Count(
            "id", filter=Q(alert_type=MedicineAlert.AlertType.EXPIRING)
        ),
    )

    total_appts = appt_stats["total"] or 0
    completed = appt_stats["completed"] or 0
    canceled = appt_stats["canceled"] or 0
    paid_count = payment_stats["paid_transactions"] or 0
    total_revenue = payment_stats["total_revenue"] or Decimal("0.00")
    avg_revenue = round(float(total_revenue) / paid_count, 2) if paid_count else 0.0

    return {
        "appointments": {
            "total": total_appts,
            "scheduled": appt_stats["scheduled"] or 0,
            "pending": appt_stats["pending"] or 0,
            "completed": completed,
            "canceled": canceled,
            "unique_patients": appt_stats["unique_patients"] or 0,
            "completion_rate": _pct(completed, total_appts),
            "cancellation_rate": _pct(canceled, total_appts),
        },
        "revenue": {
            "total_revenue": float(total_revenue),
            "paid_transactions": paid_count,
            "avg_revenue_per_visit": avg_revenue,
        },
        "pharmacy_alerts": {
            "low_stock": alert_stats["low_stock_alerts"] or 0,
            "expiring": alert_stats["expiring_alerts"] or 0,
        },
    }


def get_revenue_report(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    granularity: str = "month",
) -> dict:
    if granularity not in ("day", "month"):
        raise BusinessRuleError("granularity chỉ hỗ trợ 'day' hoặc 'month'")

    start_dt, end_dt = build_sargable_bounds(from_date, to_date)
    payment_qs = apply_datetime_range(
        Payment.objects.filter(active=True, status=Payment.PaymentStatus.PAID),
        "paid_at",
        start_dt,
        end_dt,
    )

    summary = payment_qs.aggregate(
        total_revenue=Coalesce(Sum("total_amount"), Decimal("0.00")),
        paid_transactions=Count("id"),
    )

    series = _build_revenue_series(payment_qs, granularity=granularity)

    service_rev_qs = AppointmentService.objects.filter(
        active=True,
        appointment__active=True,
        appointment__payment__active=True,
        appointment__payment__status=Payment.PaymentStatus.PAID,
    )
    service_rev_qs = apply_datetime_range(
        service_rev_qs, "appointment__payment__paid_at", start_dt, end_dt
    )
    service_revenue = service_rev_qs.aggregate(
        total=Coalesce(Sum(_LINE_TOTAL_EXPR), Decimal("0.00"))
    )["total"]

    medicine_rev_qs = PrescriptionDetail.objects.filter(
        active=True,
        prescription__active=True,
        prescription__appointment__active=True,
        prescription__appointment__payment__active=True,
        prescription__appointment__payment__status=Payment.PaymentStatus.PAID,
    )
    medicine_rev_qs = apply_datetime_range(
        medicine_rev_qs,
        "prescription__appointment__payment__paid_at",
        start_dt,
        end_dt,
    )
    medicine_revenue = medicine_rev_qs.aggregate(
        total=Coalesce(Sum(_LINE_TOTAL_EXPR), Decimal("0.00"))
    )["total"]

    total_rev = summary["total_revenue"] or Decimal("0.00")
    paid_count = summary["paid_transactions"] or 0

    return {
        "granularity": granularity,
        "total_revenue": float(total_rev),
        "paid_transactions": paid_count,
        "avg_order_value": round(float(total_rev) / paid_count, 2) if paid_count else 0.0,
        "revenue_by_source": {
            "services": float(service_revenue),
            "medicines": float(medicine_revenue),
        },
        "series": series,
    }


def get_patient_demographics_report(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
) -> dict:
    today = timezone.localdate()
    cutoff_18 = _years_ago(today, 18)
    cutoff_31 = _years_ago(today, 31)
    cutoff_61 = _years_ago(today, 61)

    start_dt, end_dt = build_sargable_bounds(from_date, to_date)
    spec_qs = Appointment.objects.filter(active=True)
    if start_dt is not None or end_dt is not None:
        # Enumerate statuses to allow range scans on the (active, status, start) composite index.
        spec_qs = spec_qs.filter(status__in=Appointment.AppointmentStatus.values)
    spec_qs = apply_datetime_range(spec_qs, "start", start_dt, end_dt)

    profile_qs = PatientProfile.objects.filter(active=True)
    if start_dt is not None or end_dt is not None:
        profile_qs = profile_qs.filter(user_id__in=spec_qs.values("user_id"))

    raw_age_groups = (
        profile_qs.annotate(
            age_group=Case(
                When(dob__gt=cutoff_18, then=Value("Trẻ em")),
                When(dob__gt=cutoff_31, then=Value("Thanh niên")),
                When(dob__gt=cutoff_61, then=Value("Trung niên")),
                default=Value("Cao tuổi"),
                output_field=CharField(),
            )
        )
        .values("age_group")
        .annotate(total=Count("user_id"))
    )
    age_map = {row["age_group"]: row["total"] for row in raw_age_groups}
    age_groups = [
        {"age_group": label, "total": age_map[label]}
        for label in _AGE_GROUP_ORDER
        if label in age_map
    ]

    genders = list(
        profile_qs.values("gender")
        .annotate(total=Count("user_id"))
        .order_by("gender")
    )

    specialties = list(
        spec_qs.values("doctor__specialty__name")
        .annotate(total=Count("user_id", distinct=True))
        .order_by("-total", "doctor__specialty__name")
    )

    return {
        "age_groups": age_groups,
        "genders": genders,
        "specialties": specialties,
    }


def get_clinical_report(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 10,
) -> dict:
    start_dt, end_dt = build_sargable_bounds(from_date, to_date)

    disease_qs = apply_datetime_range(
        Appointment.objects.filter(
            active=True,
            status=Appointment.AppointmentStatus.COMPLETED,
        ),
        "start",
        start_dt,
        end_dt,
    )
    total_completed = disease_qs.count()
    diseases = [
        {
            "diagnosis__name": row["diagnosis__name"],
            "total_appointments": row["total_appointments"],
            "percentage": _pct(row["total_appointments"], total_completed),
        }
        for row in disease_qs.values("diagnosis__name")
        .annotate(total_appointments=Count("id"))
        .order_by("-total_appointments")[:limit]
    ]

    service_qs = apply_datetime_range(
        AppointmentService.objects.filter(active=True, appointment__active=True),
        "appointment__start",
        start_dt,
        end_dt,
    )
    paid_service_filter = Q(
        appointment__payment__active=True,
        appointment__payment__status=Payment.PaymentStatus.PAID,
    )
    services = [
        {
            "service__name": row["service__name"],
            "total_quantity": row["total_quantity"] or 0,
            "total_revenue": float(row["total_revenue"] or 0),
        }
        for row in service_qs.values("service__name")
        .annotate(
            total_quantity=Sum("quantity"),
            total_revenue=Coalesce(
                Sum(_LINE_TOTAL_EXPR, filter=paid_service_filter),
                Decimal("0.00"),
            ),
        )
        .order_by("-total_quantity")[:limit]
    ]

    return {
        "diseases": diseases,
        "services": services,
    }


def get_doctor_performance_report(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 10,
) -> list[dict]:
    start_dt, end_dt = build_sargable_bounds(from_date, to_date)

    appt_filter = Q(doctor_appointments__active=True)
    if start_dt is not None:
        appt_filter &= Q(doctor_appointments__start__gte=start_dt)
    if end_dt is not None:
        appt_filter &= Q(doctor_appointments__start__lt=end_dt)

    completed_filter = appt_filter & Q(
        doctor_appointments__status=Appointment.AppointmentStatus.COMPLETED
    )
    canceled_filter = appt_filter & Q(
        doctor_appointments__status=Appointment.AppointmentStatus.CANCELED
    )
    paid_filter = Q(
        doctor_appointments__active=True,
        doctor_appointments__payment__active=True,
        doctor_appointments__payment__status=Payment.PaymentStatus.PAID,
    )
    if start_dt is not None:
        paid_filter &= Q(doctor_appointments__payment__paid_at__gte=start_dt)
    if end_dt is not None:
        paid_filter &= Q(doctor_appointments__payment__paid_at__lt=end_dt)

    rows = (
        Doctor.objects.select_related("user", "specialty")
        .annotate(
            total_appointments=Count("doctor_appointments", filter=appt_filter),
            completed_appointments=Count(
                "doctor_appointments", filter=completed_filter
            ),
            canceled_appointments=Count("doctor_appointments", filter=canceled_filter),
            review_count=Count("doctor_appointments__review", filter=completed_filter),
            avg_rating=Round(
                Avg("doctor_appointments__review__rating", filter=completed_filter), 2
            ),
            total_revenue=Coalesce(
                Sum("doctor_appointments__payment__total_amount", filter=paid_filter),
                Decimal("0.00"),
            ),
        )
        .order_by("-completed_appointments", "-total_revenue")[:limit]
    )

    annotated_rows: Any = rows
    return [
        {
            "doctor_id": doc.user_id,
            "doctor_name": f"{doc.user.first_name} {doc.user.last_name}".strip(),
            "specialty": doc.specialty.name,
            "total_appointments": doc.total_appointments,
            "completed_appointments": doc.completed_appointments,
            "canceled_appointments": doc.canceled_appointments,
            "completion_rate": _pct(
                doc.completed_appointments, doc.total_appointments
            ),
            "avg_rating": float(doc.avg_rating) if doc.avg_rating is not None else None,
            "review_count": doc.review_count,
            "total_revenue": float(doc.total_revenue),
        }
        for doc in annotated_rows
    ]


def get_pharmacy_report(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    low_stock_threshold: int = 20,
    expiring_days: int = 15,
    limit: int = 10,
) -> dict:
    today = timezone.localdate()
    expiring_cutoff = today + timedelta(days=expiring_days)

    active_meds = Medicine.objects.filter(active=True)
    summary = active_meds.aggregate(
        total_medicines=Count("id"),
        total_stock_units=Coalesce(Sum("stock"), 0),
        total_inventory_value=Coalesce(Sum(_STOCK_VALUE_EXPR), Decimal("0.00")),
        low_stock_count=Count("id", filter=Q(stock__lte=low_stock_threshold)),
        expired_count=Count("id", filter=Q(expired__lt=today)),
        expiring_soon_count=Count(
            "id", filter=Q(expired__gte=today, expired__lte=expiring_cutoff)
        ),
    )

    low_stock_medicines = list(
        active_meds.filter(stock__lte=low_stock_threshold)
        .values("id", "name", "stock", "unit", "unit_price")
        .order_by("stock", "name")[:limit]
    )
    for item in low_stock_medicines:
        item["unit_price"] = float(item["unit_price"])

    expiring_medicines = [
        {
            "id": row["id"],
            "name": row["name"],
            "stock": row["stock"],
            "unit": row["unit"],
            "expired": row["expired"].isoformat(),
            "is_expired": row["expired"] < today,
        }
        for row in active_meds.filter(expired__lte=expiring_cutoff)
        .values("id", "name", "stock", "unit", "expired")
        .order_by("expired", "name")[:limit]
    ]

    start_dt, end_dt = build_sargable_bounds(from_date, to_date)
    prescribed_qs = apply_datetime_range(
        PrescriptionDetail.objects.filter(
            active=True,
            prescription__active=True,
            prescription__appointment__active=True,
        ),
        "prescription__appointment__start",
        start_dt,
        end_dt,
    )
    paid_medicine_filter = Q(
        prescription__appointment__payment__active=True,
        prescription__appointment__payment__status=Payment.PaymentStatus.PAID,
    )
    top_prescribed = [
        {
            "medicine_id": row["medicine_id"],
            "medicine_name": row["medicine__name"],
            "total_quantity": row["total_quantity"] or 0,
            "total_revenue": float(row["total_revenue"] or 0),
        }
        for row in prescribed_qs.values("medicine_id", "medicine__name")
        .annotate(
            total_quantity=Sum("quantity"),
            total_revenue=Coalesce(
                Sum(_LINE_TOTAL_EXPR, filter=paid_medicine_filter),
                Decimal("0.00"),
            ),
        )
        .order_by("-total_quantity")[:limit]
    ]

    return {
        "summary": {
            "total_medicines": summary["total_medicines"] or 0,
            "total_stock_units": summary["total_stock_units"] or 0,
            "total_inventory_value": float(summary["total_inventory_value"] or 0),
            "low_stock_count": summary["low_stock_count"] or 0,
            "expired_count": summary["expired_count"] or 0,
            "expiring_soon_count": summary["expiring_soon_count"] or 0,
        },
        "low_stock_medicines": low_stock_medicines,
        "expiring_medicines": expiring_medicines,
        "top_prescribed_medicines": top_prescribed,
    }
