from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
import requests
from rest_framework.test import APITestCase

from medconnectapp.models import (
    Appointment,
    AppointmentService,
    Payment,
    Prescription,
    PrescriptionDetail,
    Specialty,
)
from medconnectapp.services import payments as payment_service
from medconnectapp.services.exceptions import (
    BusinessRuleError,
    InvalidStateTransitionError,
    PaymentGatewayError,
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


class CheckoutCalculationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="pay_doc", specialty=cls.specialty, phone="0970000001"
        )
        cls.patient = create_user(
            username="pay_pat", phone="0970000002", with_patient_profile=True
        )
        cls.service_a = create_service(name="Khám tổng quát", price=Decimal("150000.50"))
        cls.service_b = create_service(name="Điện tim", price=Decimal("80000.25"))
        cls.med_a = create_medicine(
            name="Thuốc A", stock=100, unit_price=Decimal("12500.75")
        )
        cls.med_b = create_medicine(
            name="Thuốc B", stock=100, unit_price=Decimal("33333.25")
        )

    def setUp(self):
        self.appointment = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )

    def test_checkout_sums_active_services_and_medicines_using_decimal(self):
        # Active services: 2 * 150000.50 = 300001.00
        AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service_a,
            quantity=2,
            unit_price=Decimal("150000.50"),
            active=True,
        )
        # Inactive service -> MUST be ignored
        AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service_b,
            quantity=5,
            unit_price=Decimal("80000.25"),
            active=False,
        )

        # Active prescription with 1 active detail (3 * 12500.75 = 37502.25)
        # and 1 inactive detail -> inactive detail MUST be ignored
        active_rx = Prescription.objects.create(
            appointment=self.appointment, active=True
        )
        PrescriptionDetail.objects.create(
            prescription=active_rx,
            medicine=self.med_a,
            quantity=3,
            dose=1,
            frequency=1,
            duration_day=3,
            unit_price=Decimal("12500.75"),
            active=True,
        )
        PrescriptionDetail.objects.create(
            prescription=active_rx,
            medicine=self.med_b,
            quantity=10,
            dose=1,
            frequency=1,
            duration_day=10,
            unit_price=Decimal("33333.25"),
            active=False,
        )

        # Inactive prescription with an active detail -> MUST be ignored
        inactive_rx = Prescription.objects.create(
            appointment=self.appointment, active=False
        )
        PrescriptionDetail.objects.create(
            prescription=inactive_rx,
            medicine=self.med_b,
            quantity=4,
            dose=1,
            frequency=1,
            duration_day=4,
            unit_price=Decimal("33333.25"),
            active=True,
        )

        expected_total = Decimal("300001.00") + Decimal("37502.25")
        calculated = payment_service.calculate_appointment_total(self.appointment)
        self.assertIsInstance(calculated, Decimal)
        self.assertEqual(calculated, expected_total)

        payment = payment_service.checkout_appointment(appointment=self.appointment)
        self.assertEqual(payment.total_amount, expected_total)
        self.assertEqual(payment.status, Payment.PaymentStatus.PENDING)

    def test_repeated_checkout_updates_pending_payment_without_duplicates(self):
        AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service_a,
            quantity=1,
            unit_price=Decimal("100000.00"),
            active=True,
        )
        payment_1 = payment_service.checkout_appointment(appointment=self.appointment)
        self.assertEqual(payment_1.total_amount, Decimal("100000.00"))

        # Add another service and checkout again
        AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service_b,
            quantity=2,
            unit_price=Decimal("50000.00"),
            active=True,
        )
        payment_2 = payment_service.checkout_appointment(appointment=self.appointment)

        self.assertEqual(payment_1.pk, payment_2.pk)
        self.assertEqual(Payment.objects.filter(appointment=self.appointment).count(), 1)
        self.assertEqual(payment_2.total_amount, Decimal("200000.00"))

    def test_checkout_rejected_for_invalid_appointment_status_or_inactive(self):
        for invalid_status in (
            Appointment.AppointmentStatus.SCHEDULED,
            Appointment.AppointmentStatus.COMPLETED,
            Appointment.AppointmentStatus.CANCELED,
        ):
            appt = create_appointment(
                patient=self.patient,
                doctor=self.doctor,
                status=invalid_status,
            )
            with self.assertRaises(InvalidStateTransitionError):
                payment_service.checkout_appointment(appointment=appt)

        inactive_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            active=False,
        )
        with self.assertRaises(BusinessRuleError):
            payment_service.checkout_appointment(appointment=inactive_appt)

        self.assertEqual(Payment.objects.count(), 0)


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class PaymentFlowAndZaloPayOrderAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="pay_api_doc", specialty=cls.specialty, phone="0971000001"
        )
        cls.patient = create_user(
            username="pay_api_pat", phone="0971000002", with_patient_profile=True
        )
        cls.service = create_service(name="Xét nghiệm", price=Decimal("250000.00"))
        cls.medicine = create_medicine(
            name="Thuốc X", stock=50, unit_price=Decimal("25000.00")
        )

    def setUp(self):
        self.client.force_authenticate(user=self.patient)

    def test_checkout_api_returns_only_active_items_and_accurate_total(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        AppointmentService.objects.create(
            appointment=appt,
            service=self.service,
            quantity=1,
            unit_price=Decimal("250000.00"),
            active=True,
        )
        AppointmentService.objects.create(
            appointment=appt,
            service=self.service,
            quantity=3,
            unit_price=Decimal("250000.00"),
            active=False,
        )
        rx = Prescription.objects.create(appointment=appt, active=True)
        PrescriptionDetail.objects.create(
            prescription=rx,
            medicine=self.medicine,
            quantity=2,
            dose=1,
            frequency=2,
            duration_day=1,
            unit_price=Decimal("25000.00"),
            active=True,
        )
        PrescriptionDetail.objects.create(
            prescription=rx,
            medicine=self.medicine,
            quantity=5,
            dose=1,
            frequency=1,
            duration_day=5,
            unit_price=Decimal("25000.00"),
            active=False,
        )

        res = self.client.post(f"/appointments/{appt.pk}/checkout/")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(Decimal(str(res.data["total_amount"])), Decimal("300000.00"))
        self.assertEqual(len(res.data["items"]), 2)
        item_types = {item["type"] for item in res.data["items"]}
        self.assertEqual(item_types, {"SERVICE", "MEDICINE"})

    def test_zero_amount_payment_completes_locally_without_calling_zalopay(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        active_rx = Prescription.objects.create(appointment=appt, active=True)
        inactive_rx = Prescription.objects.create(appointment=appt, active=False)

        payment = payment_service.checkout_appointment(appointment=appt)
        self.assertEqual(payment.total_amount, Decimal("0.00"))

        with patch("medconnectapp.utils.create_order") as mock_create_order:
            res = self.client.post(f"/payments/{payment.pk}/zalopay/")

        mock_create_order.assert_not_called()
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["status"], Payment.PaymentStatus.PAID)
        self.assertIs(res.data["requires_payment"], False)
        self.assertEqual(res.data["amount"], 0)

        payment.refresh_from_db()
        appt.refresh_from_db()
        active_rx.refresh_from_db()
        inactive_rx.refresh_from_db()

        self.assertEqual(payment.status, Payment.PaymentStatus.PAID)
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(appt.status, Appointment.AppointmentStatus.COMPLETED)
        self.assertEqual(active_rx.status, Prescription.PrescriptionStatus.PAID)
        self.assertEqual(inactive_rx.status, Prescription.PrescriptionStatus.PENDING)

    def test_zalopay_order_creation_success_saves_app_trans_id_and_returns_frontend_fields(
        self,
    ):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        AppointmentService.objects.create(
            appointment=appt,
            service=self.service,
            quantity=1,
            unit_price=Decimal("250000.00"),
            active=True,
        )
        payment = payment_service.checkout_appointment(appointment=appt)
        fake_gateway_response = {
            "return_code": 1,
            "return_message": "Giao dịch thành công",
            "order_url": "https://sandbox.fake-zalopay.local/order/abc",
            "zp_trans_token": "fake_zp_token_12345",
            "app_trans_id": f"261226_100000_{payment.pk}",
        }

        with patch(
            "medconnectapp.utils.create_order", return_value=fake_gateway_response
        ) as mock_create_order:
            res = self.client.post(f"/payments/{payment.pk}/zalopay/")

        mock_create_order.assert_called_once()
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["status"], Payment.PaymentStatus.PENDING)
        self.assertIs(res.data["requires_payment"], True)
        self.assertEqual(res.data["amount"], 250000)
        self.assertEqual(res.data["order_url"], fake_gateway_response["order_url"])
        self.assertEqual(
            res.data["zp_trans_token"], fake_gateway_response["zp_trans_token"]
        )
        self.assertEqual(
            res.data["app_trans_id"], fake_gateway_response["app_trans_id"]
        )

        payment.refresh_from_db()
        appt.refresh_from_db()
        self.assertEqual(payment.app_trans_id, fake_gateway_response["app_trans_id"])
        self.assertEqual(payment.status, Payment.PaymentStatus.PENDING)
        self.assertIsNone(payment.paid_at)
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)

    def test_zalopay_order_gateway_rejection_returns_502_and_keeps_payment_pending(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        payment = Payment.objects.create(
            appointment=appt,
            status=Payment.PaymentStatus.PENDING,
            total_amount=Decimal("150000.00"),
        )
        failed_gateway_response = {
            "return_code": 2,
            "return_message": "Invalid params",
            "app_trans_id": f"261226_100001_{payment.pk}",
        }

        with patch(
            "medconnectapp.utils.create_order", return_value=failed_gateway_response
        ):
            res = self.client.post(f"/payments/{payment.pk}/zalopay/")

        self.assertEqual(res.status_code, 502)
        payment.refresh_from_db()
        appt.refresh_from_db()
        self.assertEqual(payment.status, Payment.PaymentStatus.PENDING)
        self.assertIsNone(payment.app_trans_id)
        self.assertIsNone(payment.paid_at)
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)

    def test_zalopay_order_timeout_or_network_error_returns_502_and_not_paid(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        payment = Payment.objects.create(
            appointment=appt,
            status=Payment.PaymentStatus.PENDING,
            total_amount=Decimal("150000.00"),
        )

        for exc in (
            requests.Timeout("Gateway timeout"),
            requests.ConnectionError("Network unreachable"),
        ):
            with patch("medconnectapp.utils.create_order", side_effect=exc):
                res = self.client.post(f"/payments/{payment.pk}/zalopay/")
            self.assertEqual(res.status_code, 502)

        payment.refresh_from_db()
        appt.refresh_from_db()
        self.assertEqual(payment.status, Payment.PaymentStatus.PENDING)
        self.assertIsNone(payment.paid_at)
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)

    def test_already_paid_payment_cannot_be_paid_again(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.COMPLETED,
        )
        payment = Payment.objects.create(
            appointment=appt,
            status=Payment.PaymentStatus.PAID,
            total_amount=Decimal("200000.00"),
        )

        with patch("medconnectapp.utils.create_order") as mock_create_order:
            res = self.client.post(f"/payments/{payment.pk}/zalopay/")

        mock_create_order.assert_not_called()
        self.assertEqual(res.status_code, 400)
        with self.assertRaises(InvalidStateTransitionError):
            payment_service.initiate_zalopay_payment(payment=payment)

    def test_payment_gateway_error_raised_at_service_layer_on_bad_return_code(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        payment = Payment.objects.create(
            appointment=appt,
            status=Payment.PaymentStatus.PENDING,
            total_amount=Decimal("100000.00"),
        )
        with patch(
            "medconnectapp.utils.create_order",
            return_value={"return_code": -1, "return_message": "Rejected"},
        ):
            with self.assertRaises(PaymentGatewayError):
                payment_service.initiate_zalopay_payment(payment=payment)
