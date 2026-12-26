from decimal import Decimal
import hashlib
import hmac
from unittest.mock import patch

from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APITestCase

from medconnectapp import utils
from medconnectapp.models import (
    Appointment,
    Payment,
    Prescription,
    Specialty,
)
from medconnectapp.services import payments as payment_service
from medconnectapp.services.exceptions import (
    BusinessRuleError,
    InvalidStateTransitionError,
)
from medconnectapp.tests.helpers import (
    DUMMY_CACHES,
    TEST_STORAGES,
    build_zalopay_callback_payload,
    create_appointment,
    create_doctor,
    create_user,
    ensure_default_lookup_rows,
    requires_real_row_locking,
    run_concurrently,
)

FAKE_ZALOPAY_KEY2 = "test_fake_zalopay_key2_do_not_use_in_prod"


class VerifyCallbackUnitTests(TestCase):
    @override_settings(ZALOPAY_KEY2=FAKE_ZALOPAY_KEY2)
    def test_valid_hmac_and_json_dict_succeeds(self):
        raw_data = {
            "app_trans_id": "261226_120000_99",
            "zp_trans_id": 123456789,
            "amount": 250000,
        }
        payload = build_zalopay_callback_payload(
            data_dict=raw_data, key2=FAKE_ZALOPAY_KEY2
        )
        valid, parsed = utils.verify_callback(payload)
        self.assertTrue(valid)
        self.assertEqual(parsed, raw_data)

    @override_settings(ZALOPAY_KEY2=FAKE_ZALOPAY_KEY2)
    def test_wrong_mac_rejected(self):
        payload = build_zalopay_callback_payload(
            data_dict={"app_trans_id": "261226_1", "amount": 100000},
            key2="wrong_fake_key",
        )
        valid, _ = utils.verify_callback(payload)
        self.assertFalse(valid)

    @override_settings(ZALOPAY_KEY2=FAKE_ZALOPAY_KEY2)
    def test_missing_mac_or_data_or_non_string_data_rejected(self):
        for bad_payload in (
            {},
            {"mac": "abc"},
            {"data": '{"app_trans_id": "1"}'},
            {"mac": "abc", "data": 12345},
            {"mac": "abc", "data": {"app_trans_id": "1"}},
            {"mac": "", "data": '{"app_trans_id": "1"}'},
        ):
            valid, _ = utils.verify_callback(bad_payload)
            self.assertFalse(valid, f"Expected False for {bad_payload}")

    @override_settings(ZALOPAY_KEY2=None)
    def test_unconfigured_key2_rejected(self):
        payload = build_zalopay_callback_payload(
            data_dict={"app_trans_id": "261226_1", "amount": 100000},
            key2=FAKE_ZALOPAY_KEY2,
        )
        valid, _ = utils.verify_callback(payload)
        self.assertFalse(valid)

    @override_settings(ZALOPAY_KEY2=FAKE_ZALOPAY_KEY2)
    def test_valid_mac_with_invalid_json_or_non_dict_json_rejected(self):
        for bad_data_str in ("{not valid json", "[1, 2, 3]", '"just a string"'):
            mac = hmac.new(
                FAKE_ZALOPAY_KEY2.encode("utf-8"),
                bad_data_str.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            valid, _ = utils.verify_callback({"data": bad_data_str, "mac": mac})
            self.assertFalse(valid, f"Expected False for data={bad_data_str!r}")


@override_settings(
    CACHES=DUMMY_CACHES,
    STORAGES=TEST_STORAGES,
    ZALOPAY_KEY2=FAKE_ZALOPAY_KEY2,
)
class PaymentCallbackBusinessAndAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="cb_doc", specialty=cls.specialty, phone="0980000001"
        )
        cls.patient = create_user(
            username="cb_pat", phone="0980000002", with_patient_profile=True
        )

    def setUp(self):
        self.appointment = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.active_rx = Prescription.objects.create(
            appointment=self.appointment, active=True
        )
        self.inactive_rx = Prescription.objects.create(
            appointment=self.appointment, active=False
        )
        self.app_trans_id = f"261226_150000_{self.appointment.pk}"
        self.payment = Payment.objects.create(
            appointment=self.appointment,
            status=Payment.PaymentStatus.PENDING,
            total_amount=Decimal("320000.00"),
            app_trans_id=self.app_trans_id,
        )

    def _assert_unchanged_pending_state(self):
        self.payment.refresh_from_db()
        self.appointment.refresh_from_db()
        self.active_rx.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.PaymentStatus.PENDING)
        self.assertIsNone(self.payment.paid_at)
        self.assertIsNone(self.payment.zp_trans_id)
        self.assertEqual(self.appointment.status, Appointment.AppointmentStatus.PENDING)
        self.assertEqual(self.active_rx.status, Prescription.PrescriptionStatus.PENDING)

    def test_valid_callback_marks_payment_paid_and_completes_appointment(self):
        payload = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 987654321,
                "amount": 320000,
            },
            key2=FAKE_ZALOPAY_KEY2,
        )
        res = self.client.post("/payments/zalopay-callback/", payload, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["return_code"], 1)

        self.payment.refresh_from_db()
        self.appointment.refresh_from_db()
        self.active_rx.refresh_from_db()
        self.inactive_rx.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.PaymentStatus.PAID)
        self.assertEqual(self.payment.zp_trans_id, "987654321")
        self.assertIsNotNone(self.payment.paid_at)
        self.assertEqual(
            self.appointment.status, Appointment.AppointmentStatus.COMPLETED
        )
        self.assertEqual(self.active_rx.status, Prescription.PrescriptionStatus.PAID)
        self.assertEqual(
            self.inactive_rx.status, Prescription.PrescriptionStatus.PENDING
        )

    def test_invalid_callback_signature_rejected_without_db_mutation(self):
        payload = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 111,
                "amount": 320000,
            },
            key2="invalid_key",
        )
        res = self.client.post("/payments/zalopay-callback/", payload, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["return_code"], -1)
        self._assert_unchanged_pending_state()

    def test_callback_missing_required_fields_rejected_without_db_mutation(self):
        # Missing mac/data at outer level
        res_empty = self.client.post("/payments/zalopay-callback/", {}, format="json")
        self.assertEqual(res_empty.status_code, 200)
        self.assertEqual(res_empty.data["return_code"], -1)

        # Valid signature but missing app_trans_id inside data
        payload_no_trans_id = build_zalopay_callback_payload(
            data_dict={"zp_trans_id": 111, "amount": 320000},
            key2=FAKE_ZALOPAY_KEY2,
        )
        res_no_id = self.client.post(
            "/payments/zalopay-callback/", payload_no_trans_id, format="json"
        )
        self.assertEqual(res_no_id.status_code, 200)
        self.assertEqual(res_no_id.data["return_code"], -1)
        self._assert_unchanged_pending_state()

    def test_callback_unknown_app_trans_id_rejected(self):
        payload = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": "261226_999999_does_not_exist",
                "zp_trans_id": 222,
                "amount": 320000,
            },
            key2=FAKE_ZALOPAY_KEY2,
        )
        res = self.client.post("/payments/zalopay-callback/", payload, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["return_code"], -1)
        self._assert_unchanged_pending_state()

    def test_callback_amount_mismatch_or_missing_amount_rejected(self):
        for bad_amount in (100000, 320001, None):
            data_dict = {
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 333,
            }
            if bad_amount is not None:
                data_dict["amount"] = bad_amount
            payload = build_zalopay_callback_payload(
                data_dict=data_dict, key2=FAKE_ZALOPAY_KEY2
            )
            res = self.client.post(
                "/payments/zalopay-callback/", payload, format="json"
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data["return_code"], -1)
            self._assert_unchanged_pending_state()

    def test_callback_invalid_json_in_data_rejected(self):
        bad_json = "{broken-json"
        mac = hmac.new(
            FAKE_ZALOPAY_KEY2.encode("utf-8"),
            bad_json.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        res = self.client.post(
            "/payments/zalopay-callback/",
            {"data": bad_json, "mac": mac},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["return_code"], -1)
        self._assert_unchanged_pending_state()

    def test_duplicate_valid_callbacks_are_idempotent_and_preserve_initial_confirmation(
        self,
    ):
        first_payload = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 555001,
                "amount": 320000,
            },
            key2=FAKE_ZALOPAY_KEY2,
        )
        res_1 = self.client.post(
            "/payments/zalopay-callback/", first_payload, format="json"
        )
        self.assertEqual(res_1.status_code, 200)
        self.assertEqual(res_1.data["return_code"], 1)

        self.payment.refresh_from_db()
        original_paid_at = self.payment.paid_at
        original_zp_trans_id = self.payment.zp_trans_id
        self.assertIsNotNone(original_paid_at)
        self.assertEqual(original_zp_trans_id, "555001")

        # Second callback arrives (even with a different zp_trans_id) -> must NOT
        # re-run _mark_payment_paid, must NOT overwrite paid_at or zp_trans_id.
        second_payload = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 999999,
                "amount": 320000,
            },
            key2=FAKE_ZALOPAY_KEY2,
        )
        with patch(
            "medconnectapp.services.payments._mark_payment_paid",
            wraps=payment_service._mark_payment_paid,
        ) as spy_mark_paid:
            res_2 = self.client.post(
                "/payments/zalopay-callback/", second_payload, format="json"
            )
            spy_mark_paid.assert_not_called()

        self.assertEqual(res_2.status_code, 200)
        self.assertEqual(res_2.data["return_code"], 1)
        self.assertEqual(Payment.objects.filter(appointment=self.appointment).count(), 1)

        self.payment.refresh_from_db()
        self.appointment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.PaymentStatus.PAID)
        self.assertEqual(self.payment.paid_at, original_paid_at)
        self.assertEqual(self.payment.zp_trans_id, original_zp_trans_id)
        self.assertEqual(
            self.appointment.status, Appointment.AppointmentStatus.COMPLETED
        )

    def test_service_isolates_business_logic_with_mocked_verify_callback(self):
        with patch(
            "medconnectapp.utils.verify_callback",
            return_value=(False, "Simulated bad mac"),
        ):
            with self.assertRaises(BusinessRuleError):
                payment_service.process_zalopay_callback(raw_payload={"any": "data"})
        self._assert_unchanged_pending_state()

    def test_transaction_rollback_when_appointment_update_fails_after_payment_update(
        self,
    ):
        """If Payment update succeeds but Appointment update fails (e.g., 0 rows
        updated or DB error), the entire transaction must roll back."""
        parsed_data = {
            "app_trans_id": self.app_trans_id,
            "zp_trans_id": 777001,
            "amount": 320000,
        }
        # Simulate appointment update failing after payment row has already been updated
        with (
            patch(
                "medconnectapp.utils.verify_callback",
                return_value=(True, parsed_data),
            ),
            patch.object(
                Appointment.objects,
                "filter",
                side_effect=RuntimeError("Simulated appointment update failure"),
            ),
        ):
            with self.assertRaises(RuntimeError):
                payment_service.process_zalopay_callback(raw_payload={})

        self._assert_unchanged_pending_state()

    def test_transaction_rollback_when_appointment_status_changed_mid_update(self):
        """If Payment update runs but Appointment.objects.filter(...).update returns 0,
        InvalidStateTransitionError must roll back Payment update as well."""
        parsed_data = {
            "app_trans_id": self.app_trans_id,
            "zp_trans_id": 777002,
            "amount": 320000,
        }
        with (
            patch(
                "medconnectapp.utils.verify_callback",
                return_value=(True, parsed_data),
            ),
            patch(
                "medconnectapp.services.payments.Appointment.objects.filter"
            ) as mock_appt_filter,
        ):
            mock_appt_filter.return_value.update.return_value = 0
            with self.assertRaises(InvalidStateTransitionError):
                payment_service.process_zalopay_callback(raw_payload={})

        self._assert_unchanged_pending_state()

    def test_transaction_rollback_when_prescription_update_fails_after_appointment_update(
        self,
    ):
        """If Payment and Appointment updates succeed, but Prescription update raises,
        all changes (Payment, Appointment, Prescription) must roll back."""
        parsed_data = {
            "app_trans_id": self.app_trans_id,
            "zp_trans_id": 777003,
            "amount": 320000,
        }
        with (
            patch(
                "medconnectapp.utils.verify_callback",
                return_value=(True, parsed_data),
            ),
            patch.object(
                Prescription.objects,
                "filter",
                side_effect=RuntimeError("Simulated prescription update failure"),
            ),
        ):
            with self.assertRaises(RuntimeError):
                payment_service.process_zalopay_callback(raw_payload={})

        self._assert_unchanged_pending_state()


@requires_real_row_locking
@override_settings(ZALOPAY_KEY2=FAKE_ZALOPAY_KEY2)
class PaymentCallbackConcurrencyTests(TransactionTestCase):
    def setUp(self):
        ensure_default_lookup_rows()
        self.specialty = Specialty.objects.create(name="Nội tổng quát")
        self.doctor = create_doctor(
            username="cb_conc_doc", specialty=self.specialty, phone="0981000001"
        )
        self.patient = create_user(
            username="cb_conc_pat", phone="0981000002", with_patient_profile=True
        )
        self.appointment = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.prescription = Prescription.objects.create(
            appointment=self.appointment, active=True
        )
        self.app_trans_id = f"261226_160000_{self.appointment.pk}"
        self.payment = Payment.objects.create(
            appointment=self.appointment,
            status=Payment.PaymentStatus.PENDING,
            total_amount=Decimal("450000.00"),
            app_trans_id=self.app_trans_id,
        )

    def test_concurrent_valid_callbacks_are_idempotent_without_db_errors(self):
        payload_1 = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 888001,
                "amount": 450000,
            },
            key2=FAKE_ZALOPAY_KEY2,
        )
        payload_2 = build_zalopay_callback_payload(
            data_dict={
                "app_trans_id": self.app_trans_id,
                "zp_trans_id": 888002,
                "amount": 450000,
            },
            key2=FAKE_ZALOPAY_KEY2,
        )

        outcomes = run_concurrently(
            [
                lambda: payment_service.process_zalopay_callback(raw_payload=payload_1),
                lambda: payment_service.process_zalopay_callback(raw_payload=payload_2),
            ]
        )

        failures = [val for ok, val in outcomes if not ok]
        self.assertEqual(
            failures,
            [],
            f"Concurrent callbacks raised unexpected errors: {failures}",
        )

        results = [val for ok, val in outcomes if ok]
        self.assertEqual(len(results), 2)
        for res_payment in results:
            self.assertEqual(res_payment.pk, self.payment.pk)
            self.assertEqual(res_payment.status, Payment.PaymentStatus.PAID)

        # Winner's zp_trans_id and paid_at must be consistent across both return values
        # and persisted DB state (loser must not overwrite them).
        self.payment.refresh_from_db()
        self.appointment.refresh_from_db()
        self.prescription.refresh_from_db()

        self.assertEqual(Payment.objects.filter(appointment=self.appointment).count(), 1)
        self.assertEqual(self.payment.status, Payment.PaymentStatus.PAID)
        self.assertIsNotNone(self.payment.paid_at)
        self.assertIn(self.payment.zp_trans_id, {"888001", "888002"})
        self.assertEqual(results[0].zp_trans_id, self.payment.zp_trans_id)
        self.assertEqual(results[1].zp_trans_id, self.payment.zp_trans_id)
        self.assertEqual(
            self.appointment.status, Appointment.AppointmentStatus.COMPLETED
        )
        self.assertEqual(self.prescription.status, Prescription.PrescriptionStatus.PAID)
