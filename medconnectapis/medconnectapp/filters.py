import django_filters

from medconnectapp.models import Appointment
from medconnectapp.services.datetime_utils import build_sargable_bounds


class AppointmentFilter(django_filters.FilterSet):
    status = django_filters.ChoiceFilter(
        choices=Appointment.AppointmentStatus.choices,
    )
    start__date = django_filters.DateFilter(
        field_name="start",
        method="filter_start_date",
    )

    class Meta:
        model = Appointment
        fields = ["status", "start__date"]

    def filter_start_date(self, queryset, name, value):
        if value is None:
            return queryset

        start_dt, end_dt = build_sargable_bounds(value, value)
        lookup_kwargs = {
            "start__gte": start_dt,
            "start__lt": end_dt,
        }
        if not (self.data.get("status") or "").strip():
            # Enumerate statuses to allow range scans on the
            # (active, status, start) / (user, active, status, start, end) composite indexes.
            lookup_kwargs["status__in"] = Appointment.AppointmentStatus.values
        return queryset.filter(**lookup_kwargs)
