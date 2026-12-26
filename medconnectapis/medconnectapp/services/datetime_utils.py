from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .exceptions import BusinessRuleError


def parse_date_param(raw: str | None, field_name: str) -> date | None:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise BusinessRuleError(
            f"Tham số {field_name} phải theo định dạng YYYY-MM-DD"
        ) from exc


def parse_date_range(
    from_date_raw: str | None,
    to_date_raw: str | None,
) -> tuple[date | None, date | None]:
    from_date = parse_date_param(from_date_raw, "from_date")
    to_date = parse_date_param(to_date_raw, "to_date")
    if from_date and to_date and from_date > to_date:
        raise BusinessRuleError("from_date phải nhỏ hơn hoặc bằng to_date")
    return from_date, to_date


def build_sargable_bounds(
    from_date: date | None,
    to_date: date | None,
) -> tuple[datetime | None, datetime | None]:
    """Convert inclusive local calendar dates into half-open [start_dt, end_dt)
    timezone-aware bounds in Django's active business timezone."""
    tz = timezone.get_current_timezone()
    start_dt = (
        timezone.make_aware(datetime.combine(from_date, time.min), tz)
        if from_date
        else None
    )
    end_dt = (
        timezone.make_aware(
            datetime.combine(to_date + timedelta(days=1), time.min), tz
        )
        if to_date
        else None
    )
    return start_dt, end_dt


def apply_datetime_range(queryset, field: str, start_dt, end_dt):
    if start_dt is not None:
        queryset = queryset.filter(**{f"{field}__gte": start_dt})
    if end_dt is not None:
        queryset = queryset.filter(**{f"{field}__lt": end_dt})
    return queryset
