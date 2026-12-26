from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from medconnectapp.models import (
    Appointment,
    AppointmentService,
    PatientProfile,
    Payment,
    Prescription,
    PrescriptionDetail,
    Review,
    Specialty,
    TestResult,
    User,
)
from medconnectapp.tests.helpers import (
    DUMMY_CACHES,
    TEST_STORAGES,
    create_appointment,
    create_doctor,
    create_medicine,
    create_service,
    create_user,
    ensure_default_lookup_rows,
)


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class APIPermissionRegressionTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.admin = create_user(
            username="perm_admin",
            role=User.UserRole.ADMIN,
            phone="0960000001",
            is_superuser=True,
        )
        cls.doctor_a = create_doctor(
            username="perm_doc_a", specialty=cls.specialty, phone="0960000002"
        )
        cls.doctor_b = create_doctor(
            username="perm_doc_b", specialty=cls.specialty, phone="0960000003"
        )
        cls.patient_a = create_user(
            username="perm_pat_a",
            phone="0960000004",
            with_patient_profile=True,
        )
        cls.patient_b = create_user(
            username="perm_pat_b",
            phone="0960000005",
            with_patient_profile=True,
        )
        cls.patient_no_profile = create_user(
            username="perm_pat_noprof",
            phone="0960000006",
            with_patient_profile=False,
        )
        cls.service = create_service(name="Siêu âm", price=Decimal("200000.00"))
        cls.medicine = create_medicine(
            name="PermMed", stock=50, unit_price=Decimal("10000.00")
        )

    def setUp(self):
        self.appt_a = create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.appt_b = create_appointment(
            patient=self.patient_b,
            doctor=self.doctor_b,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.appt_a_service = AppointmentService.objects.create(
            appointment=self.appt_a,
            service=self.service,
            quantity=1,
            unit_price=self.service.price,
        )
        self.appt_a_prescription = Prescription.objects.create(appointment=self.appt_a)
        self.appt_a_detail = PrescriptionDetail.objects.create(
            prescription=self.appt_a_prescription,
            medicine=self.medicine,
            quantity=2,
            dose=1,
            frequency=2,
            duration_day=1,
            unit_price=self.medicine.unit_price,
        )
        self.payment_a = Payment.objects.create(
            appointment=self.appt_a,
            status=Payment.PaymentStatus.PENDING,
            total_amount=Decimal("220000.00"),
        )

    def test_anonymous_cannot_access_protected_endpoints(self):
        self.client.force_authenticate(user=None)
        protected_requests = [
            ("get", "/appointments/"),
            ("get", f"/appointments/{self.appt_a.pk}/"),
            ("patch", f"/appointments/{self.appt_a.pk}/"),
            ("get", "/appointments/today/"),
            ("get", "/appointments/doctors/"),
            ("get", f"/appointments/{self.appt_a.pk}/prescriptions/"),
            ("post", f"/appointments/{self.appt_a.pk}/prescriptions/"),
            ("get", f"/appointments/{self.appt_a.pk}/services/"),
            ("post", f"/appointments/{self.appt_a.pk}/services/"),
            ("post", f"/appointments/{self.appt_a.pk}/checkout/"),
            ("post", f"/appointments/{self.appt_a.pk}/review/"),
            ("patch", f"/appointment-services/{self.appt_a_service.pk}/"),
            ("get", f"/appointment-services/{self.appt_a_service.pk}/results/"),
            ("post", f"/appointment-services/{self.appt_a_service.pk}/results/"),
            ("get", f"/prescriptions/{self.appt_a_prescription.pk}/"),
            ("post", f"/prescriptions/{self.appt_a_prescription.pk}/details/"),
            ("delete", f"/prescription-details/{self.appt_a_detail.pk}/"),
            ("post", f"/payments/{self.payment_a.pk}/zalopay/"),
            ("get", "/reports/overview/"),
            ("get", "/users/current-user/"),
            ("get", "/users/current-user/patient-profile/"),
        ]
        for method, path in protected_requests:
            res = getattr(self.client, method)(path)
            self.assertEqual(
                res.status_code,
                401,
                f"Anonymous {method.upper()} {path} returned {res.status_code}",
            )

    def test_appointment_queryset_scoping_and_access_by_role(self):
        # Patient A sees only Appointment A
        self.client.force_authenticate(user=self.patient_a)
        res_list = self.client.get("/appointments/")
        self.assertEqual(res_list.status_code, 200)
        self.assertEqual([item["id"] for item in res_list.data["results"]], [self.appt_a.pk])
        self.assertEqual(self.client.get(f"/appointments/{self.appt_a.pk}/").status_code, 200)
        self.assertEqual(self.client.get(f"/appointments/{self.appt_b.pk}/").status_code, 404)

        # Patient B cannot view or patch Patient A's appointment (queryset-scoped -> 404)
        self.client.force_authenticate(user=self.patient_b)
        res_b_list = self.client.get("/appointments/")
        self.assertEqual(res_b_list.status_code, 200)
        self.assertEqual([item["id"] for item in res_b_list.data["results"]], [self.appt_b.pk])
        self.assertEqual(self.client.get(f"/appointments/{self.appt_a.pk}/").status_code, 404)
        self.assertEqual(
            self.client.patch(
                f"/appointments/{self.appt_a.pk}/",
                {"status": Appointment.AppointmentStatus.CANCELED},
                format="json",
            ).status_code,
            404,
        )

        # Doctor A accesses Appointment A but not Appointment B
        self.client.force_authenticate(user=self.doctor_a.user)
        res_da_list = self.client.get("/appointments/")
        self.assertEqual(res_da_list.status_code, 200)
        self.assertEqual([item["id"] for item in res_da_list.data["results"]], [self.appt_a.pk])
        self.assertEqual(self.client.get(f"/appointments/{self.appt_a.pk}/").status_code, 200)
        self.assertEqual(
            self.client.patch(
                f"/appointments/{self.appt_a.pk}/",
                {"symptoms": "Đau đầu"},
                format="json",
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get(f"/appointments/{self.appt_b.pk}/").status_code, 404)

        # Doctor B cannot view or update Doctor A's appointment
        self.client.force_authenticate(user=self.doctor_b.user)
        res_db_list = self.client.get("/appointments/")
        self.assertEqual(res_db_list.status_code, 200)
        self.assertEqual([item["id"] for item in res_db_list.data["results"]], [self.appt_b.pk])
        self.assertEqual(self.client.get(f"/appointments/{self.appt_a.pk}/").status_code, 404)
        self.assertEqual(
            self.client.patch(
                f"/appointments/{self.appt_a.pk}/",
                {"symptoms": "Doctor B tamper"},
                format="json",
            ).status_code,
            404,
        )
        self.appt_a.refresh_from_db()
        self.assertEqual(self.appt_a.symptoms, "Đau đầu")

    def test_prescription_and_service_creation_restricted_to_assigned_doctor(self):
        # Patient A is in Appointment queryset -> hits AppointmentDoctor object permission -> 403
        self.client.force_authenticate(user=self.patient_a)
        self.assertEqual(
            self.client.post(f"/appointments/{self.appt_a.pk}/prescriptions/").status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/appointments/{self.appt_a.pk}/services/",
                {"service": self.service.pk, "quantity": 1},
                format="json",
            ).status_code,
            403,
        )

        # Unrelated users are outside Appointment queryset -> 404
        for user in (self.patient_b, self.doctor_b.user, self.admin):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.post(
                    f"/appointments/{self.appt_a.pk}/prescriptions/"
                ).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(
                    f"/appointments/{self.appt_a.pk}/services/",
                    {"service": self.service.pk, "quantity": 1},
                    format="json",
                ).status_code,
                404,
            )

        # Doctor A succeeds
        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.post(f"/appointments/{self.appt_a.pk}/prescriptions/").status_code,
            201,
        )
        self.assertEqual(
            self.client.post(
                f"/appointments/{self.appt_a.pk}/services/",
                {"service": self.service.pk, "quantity": 2},
                format="json",
            ).status_code,
            201,
        )

    def test_object_level_permissions_on_prescription_service_and_test_result_viewsets(
        self,
    ):
        # Non-assigned users hit object-level AppointmentDoctor -> 403
        for user in (self.patient_a, self.patient_b, self.doctor_b.user, self.admin):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.get(
                    f"/prescriptions/{self.appt_a_prescription.pk}/"
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    f"/prescriptions/{self.appt_a_prescription.pk}/details/",
                    {
                        "medicine": self.medicine.pk,
                        "quantity": 1,
                        "dose": 1,
                        "frequency": 1,
                        "duration_day": 1,
                    },
                    format="json",
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.delete(
                    f"/prescription-details/{self.appt_a_detail.pk}/"
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    f"/appointment-services/{self.appt_a_service.pk}/",
                    {"quantity": 5},
                    format="json",
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    f"/appointment-services/{self.appt_a_service.pk}/results/",
                    {
                        "result_type": TestResult.ResultType.ULTRASOUND,
                        "conclusion": "Tampered",
                    },
                    format="json",
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(
                    f"/appointment-services/{self.appt_a_service.pk}/results/"
                ).status_code,
                403,
            )

        # Assigned Doctor A can read prescription, update service, create & read test result,
        # add and delete prescription detail
        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.get(f"/prescriptions/{self.appt_a_prescription.pk}/").status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/appointment-services/{self.appt_a_service.pk}/",
                {"quantity": 2},
                format="json",
            ).status_code,
            200,
        )
        res_tr = self.client.post(
            f"/appointment-services/{self.appt_a_service.pk}/results/",
            {
                "result_type": TestResult.ResultType.ULTRASOUND,
                "conclusion": "Bình thường",
            },
            format="json",
        )
        self.assertEqual(res_tr.status_code, 201, res_tr.data)
        self.assertEqual(
            self.client.get(
                f"/appointment-services/{self.appt_a_service.pk}/results/"
            ).status_code,
            200,
        )

        # Even after TestResult exists, Patient A / Patient B / Doctor B / Admin cannot
        # call AppointmentServiceViewSet.test_results directly (AppointmentDoctor policy)
        for user in (self.patient_a, self.patient_b, self.doctor_b.user, self.admin):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.get(
                    f"/appointment-services/{self.appt_a_service.pk}/results/"
                ).status_code,
                403,
            )

        # Patient A can still view their appointment detail (which embeds services & test_result)
        self.client.force_authenticate(user=self.patient_a)
        res_appt = self.client.get(f"/appointments/{self.appt_a.pk}/")
        self.assertEqual(res_appt.status_code, 200)
        self.assertEqual(
            res_appt.data["services"][0]["test_result"]["conclusion"], "Bình thường"
        )

    def test_checkout_payment_and_review_restricted_to_appointment_owner(self):
        # Doctor A is in Appointment queryset -> hits AppointmentOwner -> 403
        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.post(f"/appointments/{self.appt_a.pk}/checkout/").status_code,
            403,
        )

        # Unrelated users cannot checkout Patient A's appointment (queryset-scoped -> 404)
        for user in (self.patient_b, self.doctor_b.user, self.admin):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.post(f"/appointments/{self.appt_a.pk}/checkout/").status_code,
                404,
            )

        # Non-owners cannot initiate ZaloPay on Patient A's payment (object-level -> 403)
        for user in (self.patient_b, self.doctor_a.user, self.doctor_b.user, self.admin):
            self.client.force_authenticate(user=user)
            with patch("medconnectapp.utils.create_order") as mock_create_order:
                res = self.client.post(f"/payments/{self.payment_a.pk}/zalopay/")
                self.assertEqual(res.status_code, 403)
                mock_create_order.assert_not_called()

        # Patient A owns Appointment A -> checkout succeeds
        self.client.force_authenticate(user=self.patient_a)
        self.assertEqual(
            self.client.post(f"/appointments/{self.appt_a.pk}/checkout/").status_code,
            201,
        )

        # Review requires COMPLETED appointment + AppointmentOwner
        completed_appt = create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.COMPLETED,
        )
        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.post(
                f"/appointments/{completed_appt.pk}/review/",
                {"rating": 5, "comment": "Self review"},
                format="json",
            ).status_code,
            403,
        )
        for user in (self.patient_b, self.doctor_b.user, self.admin):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.post(
                    f"/appointments/{completed_appt.pk}/review/",
                    {"rating": 5, "comment": "Other user review"},
                    format="json",
                ).status_code,
                404,
            )
        self.assertEqual(Review.objects.count(), 0)

        self.client.force_authenticate(user=self.patient_a)
        res_review = self.client.post(
            f"/appointments/{completed_appt.pk}/review/",
            {"rating": 5, "comment": "Bác sĩ tận tâm"},
            format="json",
        )
        self.assertEqual(res_review.status_code, 201, res_review.data)
        self.assertEqual(Review.objects.count(), 1)

    def test_reports_api_restricted_to_admin_only(self):
        report_paths = [
            "/reports/overview/",
            "/reports/revenue/",
            "/reports/patients/",
            "/reports/clinical/",
            "/reports/doctors/",
            "/reports/pharmacy/",
        ]
        for user in (self.patient_a, self.doctor_a.user):
            self.client.force_authenticate(user=user)
            for path in report_paths:
                res = self.client.get(path)
                self.assertEqual(
                    res.status_code,
                    403,
                    f"{user.role} GET {path} returned {res.status_code}",
                )

        self.client.force_authenticate(user=self.admin)
        for path in report_paths:
            res = self.client.get(path)
            self.assertEqual(
                res.status_code,
                200,
                f"Admin GET {path} returned {res.status_code}: {res.data}",
            )

    def test_registration_ignores_forged_role_and_privilege_flags(self):
        self.client.force_authenticate(user=None)
        for attempted_role in (User.UserRole.ADMIN, User.UserRole.DOCTOR):
            username = f"reg_{attempted_role.lower()}"
            res = self.client.post(
                "/users/",
                {
                    "username": username,
                    "password": "StrongPassword123!",
                    "first_name": "New",
                    "last_name": "Patient",
                    "email": f"{username}@example.com",
                    "phone": "0912345678",
                    "role": attempted_role,
                    "is_staff": True,
                    "is_superuser": True,
                },
                format="json",
            )
            self.assertEqual(res.status_code, 201, res.data)
            created_user = User.objects.get(username=username)
            self.assertEqual(created_user.role, User.UserRole.PATIENT)
            self.assertFalse(created_user.is_staff)
            self.assertFalse(created_user.is_superuser)


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class SafeHTTPMethodsNoSideEffectsTests(APITestCase):
    """Regression tests ensuring HEAD (as well as GET/OPTIONS) never trigger
    write branches on mapped actions (prescriptions, services, test results,
    current user, patient profile)."""

    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="head_doc", specialty=cls.specialty, phone="0961000001"
        )
        cls.patient_with_profile = create_user(
            username="head_pat_1",
            phone="0961000002",
            with_patient_profile=True,
        )
        cls.patient_without_profile = create_user(
            username="head_pat_2",
            phone="0961000003",
            with_patient_profile=False,
        )
        cls.service = create_service(name="X-Quang", price=Decimal("180000.00"))
        cls.medicine = create_medicine(name="HeadTestMed", stock=30)

    def setUp(self):
        self.appointment = create_appointment(
            patient=self.patient_with_profile,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )

    def test_head_get_options_on_appointment_prescriptions_and_services_have_no_side_effects(
        self,
    ):
        # Initially zero prescriptions and zero appointment services
        initial_appt_updated_at = self.appointment.updated_at
        initial_stock = self.medicine.stock

        for actor in (self.doctor.user, self.patient_with_profile):
            self.client.force_authenticate(user=actor)
            for path in (
                f"/appointments/{self.appointment.pk}/prescriptions/",
                f"/appointments/{self.appointment.pk}/services/",
            ):
                for method in ("head", "get", "options"):
                    res = getattr(self.client, method)(path)
                    self.assertEqual(
                        res.status_code,
                        200,
                        f"{method.upper()} {path} as {actor.role} returned {res.status_code}",
                    )

        self.assertEqual(Prescription.objects.count(), 0)
        self.assertEqual(AppointmentService.objects.count(), 0)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.updated_at, initial_appt_updated_at)
        self.assertEqual(self.appointment.status, Appointment.AppointmentStatus.PENDING)
        self.assertTrue(self.appointment.active)
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, initial_stock)

    def test_head_on_test_results_does_not_create_when_missing_or_mutate_when_existing(
        self,
    ):
        appt_service = AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service,
            quantity=1,
            unit_price=self.service.price,
        )
        initial_svc_updated_at = appt_service.updated_at
        self.client.force_authenticate(user=self.doctor.user)

        # Resource does not exist yet -> HEAD & GET must return 404 and create nothing
        res_head_missing = self.client.head(
            f"/appointment-services/{appt_service.pk}/results/"
        )
        self.assertEqual(res_head_missing.status_code, 404)
        res_get_missing = self.client.get(
            f"/appointment-services/{appt_service.pk}/results/"
        )
        self.assertEqual(res_get_missing.status_code, 404)
        res_opt_missing = self.client.options(
            f"/appointment-services/{appt_service.pk}/results/"
        )
        self.assertEqual(res_opt_missing.status_code, 200)
        self.assertEqual(TestResult.objects.count(), 0)

        # Once TestResult exists -> HEAD returns 200 and does not mutate updated_at/active
        tr = TestResult.objects.create(
            appointment_service=appt_service,
            tested_by=self.doctor,
            result_type=TestResult.ResultType.XRAY,
            conclusion="Ổn định",
        )
        initial_tr_updated_at = tr.updated_at

        res_head_existing = self.client.head(
            f"/appointment-services/{appt_service.pk}/results/"
        )
        self.assertEqual(res_head_existing.status_code, 200)
        self.assertEqual(TestResult.objects.count(), 1)

        tr.refresh_from_db()
        appt_service.refresh_from_db()
        self.assertEqual(tr.updated_at, initial_tr_updated_at)
        self.assertTrue(tr.active)
        self.assertEqual(appt_service.updated_at, initial_svc_updated_at)

    def test_head_get_options_on_current_user_and_patient_profile_have_no_side_effects(
        self,
    ):
        # User WITH profile
        user = self.patient_with_profile
        profile = user.patient_profile
        initial_user_updated_at = user.updated_at
        initial_profile_updated_at = profile.updated_at

        self.client.force_authenticate(user=user)
        for path in ("/users/current-user/", "/users/current-user/patient-profile/"):
            for method in ("head", "get", "options"):
                res = getattr(self.client, method)(path)
                self.assertEqual(
                    res.status_code,
                    200,
                    f"{method.upper()} {path} returned {res.status_code}",
                )

        user.refresh_from_db()
        profile.refresh_from_db()
        self.assertEqual(user.updated_at, initial_user_updated_at)
        self.assertEqual(profile.updated_at, initial_profile_updated_at)
        self.assertTrue(profile.active)

        # User WITHOUT profile -> HEAD/GET on patient-profile must return 404 and create nothing
        user_no_prof = self.patient_without_profile
        initial_no_prof_updated_at = user_no_prof.updated_at
        self.client.force_authenticate(user=user_no_prof)

        res_head = self.client.head("/users/current-user/patient-profile/")
        self.assertEqual(res_head.status_code, 404)
        res_get = self.client.get("/users/current-user/patient-profile/")
        self.assertEqual(res_get.status_code, 404)
        res_opt = self.client.options("/users/current-user/patient-profile/")
        self.assertEqual(res_opt.status_code, 200)

        self.assertFalse(PatientProfile.objects.filter(user=user_no_prof).exists())
        user_no_prof.refresh_from_db()
        self.assertEqual(user_no_prof.updated_at, initial_no_prof_updated_at)
