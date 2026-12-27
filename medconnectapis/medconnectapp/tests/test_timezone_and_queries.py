from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from medconnectapp.admin import admin_site
from medconnectapp.models import (
    Appointment,
    Disease,
    Doctor,
    DoctorSchedule,
    PatientProfile,
    Payment,
    Specialty,
    User,
)
from medconnectapp.services import reports as report_service

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}


class BaseClinicTestMixin:
    @classmethod
    def setUpTestData(cls):
        cls.disease, _ = Disease.objects.get_or_create(
            id=1, defaults={"name": "Cảm cúm"}
        )
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.admin_user = User.objects.create_superuser(
            username="tz_admin",
            password="StrongPassword123!",
            email="tz_admin@example.com",
            phone="0900000001",
            role=User.UserRole.ADMIN,
        )
        cls.doctor_user = User.objects.create_user(
            username="tz_doctor",
            password="StrongPassword123!",
            first_name="Le",
            last_name="Binh",
            email="tz_doctor@example.com",
            phone="0900000002",
            role=User.UserRole.DOCTOR,
        )
        cls.doctor = Doctor.objects.create(
            user=cls.doctor_user,
            specialty=cls.specialty,
        )
        cls.patient = User.objects.create_user(
            username="tz_patient",
            password="StrongPassword123!",
            first_name="Nguyen",
            last_name="An",
            email="tz_patient@example.com",
            phone="0900000003",
            role=User.UserRole.PATIENT,
        )
        cls.other_patient = User.objects.create_user(
            username="tz_other_patient",
            password="StrongPassword123!",
            first_name="Tran",
            last_name="Binh",
            email="tz_other@example.com",
            phone="0900000004",
            role=User.UserRole.PATIENT,
        )
        PatientProfile.objects.create(
            user=cls.patient,
            gender=PatientProfile.Gender.MALE,
            dob=date(1998, 5, 20),
            weight=65.0,
            height=172,
        )
        PatientProfile.objects.create(
            user=cls.other_patient,
            gender=PatientProfile.Gender.FEMALE,
            dob=date(1995, 3, 10),
            weight=54.0,
            height=162,
        )


class AppointmentDatetimeInputTests(BaseClinicTestMixin, APITestCase):
    def setUp(self):
        self.client.force_authenticate(user=self.patient)
        # Future VN day so booking is always in the future
        self.target_date = timezone.localdate() + timedelta(days=10)
        shift_start = datetime(
            self.target_date.year,
            self.target_date.month,
            self.target_date.day,
            0,
            0,
            tzinfo=VN_TZ,
        )
        DoctorSchedule.objects.create(
            doctor=self.doctor,
            start_time=shift_start,
            hours=23,
            duration=30,
        )

    def test_iso8601_with_vietnam_offset_0900_stored_as_0200_utc(self):
        date_str = self.target_date.isoformat()
        res = self.client.post(
            "/appointments/",
            {
                "doctor": self.doctor.pk,
                "start": f"{date_str}T09:00:00+07:00",
                "reason": "Khám sáng",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        appt = Appointment.objects.get(pk=res.data["id"])
        expected_utc = datetime(
            self.target_date.year,
            self.target_date.month,
            self.target_date.day,
            2,
            0,
            tzinfo=dt_timezone.utc,
        )
        self.assertEqual(appt.start.astimezone(dt_timezone.utc), expected_utc)

    def test_iso8601_with_vietnam_offset_0030_crosses_utc_day_correctly(self):
        date_str = self.target_date.isoformat()
        prev_day = self.target_date - timedelta(days=1)
        res = self.client.post(
            "/appointments/",
            {
                "doctor": self.doctor.pk,
                "start": f"{date_str}T00:30:00+07:00",
                "reason": "Khám đêm",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        appt = Appointment.objects.get(pk=res.data["id"])
        expected_utc = datetime(
            prev_day.year,
            prev_day.month,
            prev_day.day,
            17,
            30,
            tzinfo=dt_timezone.utc,
        )
        self.assertEqual(appt.start.astimezone(dt_timezone.utc), expected_utc)

    def test_legacy_naive_datetime_remains_backward_compatible(self):
        date_str = self.target_date.isoformat()
        res = self.client.post(
            "/appointments/",
            {
                "doctor": self.doctor.pk,
                "start": f"{date_str} 09:00:00",
                "reason": "Legacy client",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        appt = Appointment.objects.get(pk=res.data["id"])
        expected_utc = datetime(
            self.target_date.year,
            self.target_date.month,
            self.target_date.day,
            2,
            0,
            tzinfo=dt_timezone.utc,
        )
        self.assertEqual(appt.start.astimezone(dt_timezone.utc), expected_utc)


class AppointmentDateFilteringTests(BaseClinicTestMixin, APITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.before_day = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
            start=datetime(2026, 12, 25, 23, 59, 59, tzinfo=VN_TZ),
        )
        cls.at_midnight = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
            start=datetime(2026, 12, 26, 0, 0, 0, tzinfo=VN_TZ),
        )
        cls.at_0030 = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            start=datetime(2026, 12, 26, 0, 30, 0, tzinfo=VN_TZ),
        )
        cls.at_0900 = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.COMPLETED,
            start=datetime(2026, 12, 26, 9, 0, 0, tzinfo=VN_TZ),
        )
        cls.at_235959 = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.CANCELED,
            start=datetime(2026, 12, 26, 23, 59, 59, tzinfo=VN_TZ),
        )
        cls.at_235959_us = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
            start=datetime(2026, 12, 26, 23, 59, 59, 999999, tzinfo=VN_TZ),
        )
        cls.next_day = Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
            start=datetime(2026, 12, 27, 0, 0, 0, tzinfo=VN_TZ),
        )
        cls.other_user_appt = Appointment.objects.create(
            user=cls.other_patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
            start=datetime(2026, 12, 26, 10, 0, 0, tzinfo=VN_TZ),
        )

    def test_filter_start_date_respects_exact_vietnam_day_boundaries(self):
        self.client.force_authenticate(user=self.patient)
        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get("/appointments/?start__date=2026-12-26")

        self.assertEqual(res.status_code, 200, res.data)
        returned_ids = {item["id"] for item in res.data["results"]}
        expected_ids = {
            self.at_midnight.id,
            self.at_0030.id,
            self.at_0900.id,
            self.at_235959.id,
            self.at_235959_us.id,
        }
        self.assertEqual(returned_ids, expected_ids)
        self.assertNotIn(self.before_day.id, returned_ids)
        self.assertNotIn(self.next_day.id, returned_ids)
        self.assertNotIn(self.other_user_appt.id, returned_ids)

        # Ensure application-layer range filtering does not rely on CONVERT_TZ()
        for q in ctx:
            self.assertNotIn("CONVERT_TZ", q["sql"].upper())

    def test_filter_start_date_combined_with_status_avoids_redundant_in(self):
        self.client.force_authenticate(user=self.patient)
        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get(
                "/appointments/?start__date=2026-12-26&status=PENDING"
            )

        self.assertEqual(res.status_code, 200, res.data)
        returned_ids = [item["id"] for item in res.data["results"]]
        self.assertEqual(returned_ids, [self.at_0030.id])

        appt_sqls = [
            q["sql"]
            for q in ctx
            if "medconnectapp_appointment" in q["sql"] and "SELECT" in q["sql"].upper()
        ]
        self.assertTrue(appt_sqls)
        for sql in appt_sqls:
            self.assertNotIn(" IN (", sql.upper())

    def test_filter_start_date_invalid_date_returns_400(self):
        self.client.force_authenticate(user=self.patient)
        for bad_value in ("not-a-date", "2026-02-30", "26-12-2026"):
            res = self.client.get(f"/appointments/?start__date={bad_value}")
            self.assertEqual(
                res.status_code, 400, f"Expected 400 for start__date={bad_value}"
            )

    def test_user_scope_prevents_seeing_other_patients_appointments(self):
        self.client.force_authenticate(user=self.other_patient)
        res = self.client.get("/appointments/?start__date=2026-12-26")
        self.assertEqual(res.status_code, 200)
        returned_ids = [item["id"] for item in res.data["results"]]
        self.assertEqual(returned_ids, [self.other_user_appt.id])

    def test_today_action_uses_vietnam_day_bounds_and_doctor_permission(self):
        self.client.force_authenticate(user=self.patient)
        res_forbidden = self.client.get("/appointments/today/")
        self.assertEqual(res_forbidden.status_code, 403)

        self.client.force_authenticate(user=self.doctor_user)
        with patch(
            "medconnectapp.views.timezone.localdate",
            return_value=date(2026, 12, 26),
        ):
            with CaptureQueriesContext(connection) as ctx:
                res = self.client.get("/appointments/today/")

        self.assertEqual(res.status_code, 200, res.data)
        returned_ids = {item["id"] for item in res.data}
        # Includes SCHEDULED, PENDING, COMPLETED on 2026-12-26 VN (excludes CANCELED & other days)
        expected_ids = {
            self.at_midnight.id,
            self.at_0030.id,
            self.at_0900.id,
            self.at_235959_us.id,
            self.other_user_appt.id,
        }
        self.assertEqual(returned_ids, expected_ids)
        self.assertNotIn(self.at_235959.id, returned_ids)
        self.assertNotIn(self.before_day.id, returned_ids)
        self.assertNotIn(self.next_day.id, returned_ids)
        for q in ctx:
            self.assertNotIn("CONVERT_TZ", q["sql"].upper())


class RevenueReportTimezoneTests(BaseClinicTestMixin, APITestCase):
    def _create_payment(self, *, status, amount, paid_at, start):
        appt = Appointment.objects.create(
            user=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.COMPLETED
            if status == Payment.PaymentStatus.PAID
            else Appointment.AppointmentStatus.PENDING,
            start=start,
        )
        return Payment.objects.create(
            appointment=appt,
            status=status,
            total_amount=Decimal(amount),
            paid_at=paid_at,
        )

    def test_empty_payment_queryset_returns_zero_and_empty_series(self):
        for has_tz in (False, True):
            with patch(
                "medconnectapp.services.reports._database_supports_named_timezones",
                return_value=has_tz,
            ):
                rep = report_service.get_revenue_report(granularity="month")
                self.assertEqual(rep["total_revenue"], 0.0)
                self.assertEqual(rep["paid_transactions"], 0)
                self.assertEqual(rep["series"], [])

    def test_paid_at_1800_utc_dec31_counts_in_jan_2027_for_both_paths(self):
        # 2026-12-31T18:00:00Z == 2027-01-01T01:00:00+07:00
        utc_paid_at = datetime(2026, 12, 31, 18, 0, 0, tzinfo=dt_timezone.utc)
        self._create_payment(
            status=Payment.PaymentStatus.PAID,
            amount="350000.00",
            paid_at=utc_paid_at,
            start=utc_paid_at,
        )
        # PENDING and FAILED payments must never be counted in revenue
        self._create_payment(
            status=Payment.PaymentStatus.PENDING,
            amount="999000.00",
            paid_at=None,
            start=utc_paid_at,
        )
        self._create_payment(
            status=Payment.PaymentStatus.FAILED,
            amount="888000.00",
            paid_at=utc_paid_at,
            start=utc_paid_at,
        )

        # Always test Python fallback path (DB without zoneinfo definitions)
        with patch(
            "medconnectapp.services.reports._database_supports_named_timezones",
            return_value=False,
        ):
            dec_rep = report_service.get_revenue_report(
                from_date=date(2026, 12, 1),
                to_date=date(2026, 12, 31),
                granularity="month",
            )
            self.assertEqual(dec_rep["total_revenue"], 0.0)
            self.assertEqual(dec_rep["series"], [])

            jan_month = report_service.get_revenue_report(
                from_date=date(2027, 1, 1),
                to_date=date(2027, 1, 31),
                granularity="month",
            )
            self.assertEqual(jan_month["total_revenue"], 350000.0)
            self.assertEqual(
                jan_month["series"],
                [{"period": "01/2027", "total_revenue": 350000.0, "transactions": 1}],
            )

            jan_day = report_service.get_revenue_report(
                from_date=date(2027, 1, 1),
                to_date=date(2027, 1, 31),
                granularity="day",
            )
            self.assertEqual(
                jan_day["series"],
                [
                    {
                        "period": "2027-01-01",
                        "total_revenue": 350000.0,
                        "transactions": 1,
                    }
                ],
            )

        # Test SQL path too when running on a DB backend with timezone support
        if connection.vendor != "mysql" or connection.features.has_zoneinfo_database:
            with patch(
                "medconnectapp.services.reports._database_supports_named_timezones",
                return_value=True,
            ):
                jan_month_sql = report_service.get_revenue_report(
                    from_date=date(2027, 1, 1),
                    to_date=date(2027, 1, 31),
                    granularity="month",
                )
                jan_day_sql = report_service.get_revenue_report(
                    from_date=date(2027, 1, 1),
                    to_date=date(2027, 1, 31),
                    granularity="day",
                )
                self.assertEqual(jan_month_sql["series"], jan_month["series"])
                self.assertEqual(jan_day_sql["series"], jan_day["series"])

    @override_settings(STORAGES=TEST_STORAGES)
    def test_revenue_api_and_admin_stats_succeed_without_zoneinfo_database(self):
        utc_paid_at = datetime(2026, 12, 31, 18, 0, 0, tzinfo=dt_timezone.utc)
        self._create_payment(
            status=Payment.PaymentStatus.PAID,
            amount="250000.00",
            paid_at=utc_paid_at,
            start=utc_paid_at,
        )

        self.client.force_authenticate(user=self.admin_user)
        with patch(
            "medconnectapp.services.reports._database_supports_named_timezones",
            return_value=False,
        ):
            for gran in ("day", "month"):
                res = self.client.get(
                    f"/reports/revenue/?from_date=2027-01-01&to_date=2027-01-31&granularity={gran}"
                )
                self.assertEqual(res.status_code, 200, res.data)
                self.assertEqual(res.data["total_revenue"], 250000.0)
                self.assertEqual(len(res.data["series"]), 1)

            rf = RequestFactory()
            req = rf.get("/admin/stats/?from_date=2027-01-01&to_date=2027-01-31")
            req.user = self.admin_user
            resp = admin_site.stats(req)
            resp.render()
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context_data["total_revenue"], 250000.0)
            self.assertEqual(
                resp.context_data["revenue_by_month"],
                [{"month": "01/2027", "monthly_total": 250000.0}],
            )


class QueryOptimizationEquivalenceTests(BaseClinicTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Create one appointment per enum value inside target day + one outside
        in_day = datetime(2026, 12, 26, 9, 0, tzinfo=VN_TZ)
        out_day = datetime(2026, 12, 28, 9, 0, tzinfo=VN_TZ)

        for idx, st in enumerate(Appointment.AppointmentStatus.values):
            Appointment.objects.create(
                user=cls.patient if idx % 2 == 0 else cls.other_patient,
                doctor=cls.doctor,
                status=st,
                start=in_day + timedelta(hours=idx),
            )
        Appointment.objects.create(
            user=cls.patient,
            doctor=cls.doctor,
            status=Appointment.AppointmentStatus.COMPLETED,
            start=out_day,
        )

    def test_status_in_enum_matches_unfiltered_status_results(self):
        from medconnectapp.services.datetime_utils import build_sargable_bounds

        start_dt, end_dt = build_sargable_bounds(date(2026, 12, 26), date(2026, 12, 26))

        baseline_ids = set(
            Appointment.objects.filter(
                active=True,
                start__gte=start_dt,
                start__lt=end_dt,
            ).values_list("id", flat=True)
        )
        optimized_ids = set(
            Appointment.objects.filter(
                active=True,
                status__in=Appointment.AppointmentStatus.values,
                start__gte=start_dt,
                start__lt=end_dt,
            ).values_list("id", flat=True)
        )
        self.assertEqual(len(baseline_ids), len(Appointment.AppointmentStatus.values))
        self.assertEqual(optimized_ids, baseline_ids)

        overview = report_service.get_overview_report(
            from_date=date(2026, 12, 26),
            to_date=date(2026, 12, 26),
        )
        self.assertEqual(overview["appointments"]["total"], 4)
        self.assertEqual(overview["appointments"]["scheduled"], 1)
        self.assertEqual(overview["appointments"]["pending"], 1)
        self.assertEqual(overview["appointments"]["completed"], 1)
        self.assertEqual(overview["appointments"]["canceled"], 1)
        self.assertEqual(overview["appointments"]["unique_patients"], 2)

        demo = report_service.get_patient_demographics_report(
            from_date=date(2026, 12, 26),
            to_date=date(2026, 12, 26),
        )
        self.assertEqual(demo["specialties"][0]["total"], 2)
        self.assertEqual(sum(g["total"] for g in demo["genders"]), 2)
