from django.contrib import admin
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.html import format_html
from django_celery_beat.admin import (
    ClockedScheduleAdmin,
    CrontabScheduleAdmin,
    PeriodicTaskAdmin,
)
from django_celery_beat.models import (
    ClockedSchedule,
    CrontabSchedule,
    IntervalSchedule,
    PeriodicTask,
    SolarSchedule,
)

from medconnectapp.services import BusinessRuleError
from medconnectapp.services import reports as report_service

from . import models


class MyAdminSite(admin.AdminSite):
    site_header = "MedConnectApp"

    def get_urls(self):
        return [
            path("stats/", self.admin_view(self.stats), name="admin-stats")
        ] + super().get_urls()

    def stats(self, request):
        from_date_raw = request.GET.get("from_date") or ""
        to_date_raw = request.GET.get("to_date") or ""
        try:
            from_date, to_date = report_service.parse_date_range(
                from_date_raw, to_date_raw
            )
        except BusinessRuleError:
            from_date = to_date = None
            from_date_raw = to_date_raw = ""

        demographics = report_service.get_patient_demographics_report(
            from_date=from_date, to_date=to_date
        )
        clinical = report_service.get_clinical_report(
            from_date=from_date, to_date=to_date, limit=50
        )
        revenue = report_service.get_revenue_report(
            from_date=from_date, to_date=to_date, granularity="month"
        )

        revenue_by_month = [
            {
                "month": item["period"],
                "monthly_total": item["total_revenue"],
            }
            for item in revenue["series"]
        ]

        context = {
            **self.each_context(request),
            "age_groups": demographics["age_groups"],
            "genders": demographics["genders"],
            "specialties": demographics["specialties"],
            "services": clinical["services"],
            "diseases": clinical["diseases"],
            "total_revenue": revenue["total_revenue"],
            "revenue_by_month": revenue_by_month,
            "from_date": from_date_raw,
            "to_date": to_date_raw,
        }

        return TemplateResponse(request, "admin/stats.html", context)


class MyServiceAdmin(admin.ModelAdmin):
    readonly_fields = ["image_view"]

    def image_view(self, service):
        if service.image:
            return format_html('<img src="{}" width="400" />', service.image.url)
        return None


class MyUserAdmin(admin.ModelAdmin):
    readonly_fields = ["image_view"]

    def image_view(self, user):
        if user.avatar:
            return format_html('<img src="{}" width="400" />', user.avatar.url)
        return None


class MySpecialtyAdmin(admin.ModelAdmin):
    readonly_fields = ["image_view"]

    def image_view(self, specialty):
        if specialty.image:
            return format_html('<img src="{}" width="200" />', specialty.image.url)
        return None


admin_site = MyAdminSite()

admin_site.register(models.Specialty, MySpecialtyAdmin)
admin_site.register(models.User, MyUserAdmin)
admin_site.register(models.Doctor, admin.ModelAdmin)
admin_site.register(models.PatientProfile, admin.ModelAdmin)
admin_site.register(models.DoctorSchedule, admin.ModelAdmin)
admin_site.register(models.MedicineCategory, admin.ModelAdmin)
admin_site.register(models.Medicine, admin.ModelAdmin)
admin_site.register(models.Disease, admin.ModelAdmin)
admin_site.register(models.Service, MyServiceAdmin)
admin_site.register(models.Appointment, admin.ModelAdmin)
admin_site.register(models.Prescription, admin.ModelAdmin)
admin_site.register(models.PrescriptionDetail, admin.ModelAdmin)
admin_site.register(models.AppointmentService, admin.ModelAdmin)
admin_site.register(models.Payment, admin.ModelAdmin)
admin_site.register(PeriodicTask, PeriodicTaskAdmin)
admin_site.register(IntervalSchedule)
admin_site.register(CrontabSchedule, CrontabScheduleAdmin)
admin_site.register(SolarSchedule)
admin_site.register(ClockedSchedule, ClockedScheduleAdmin)
admin_site.register(models.MedicineAlert, admin.ModelAdmin)
