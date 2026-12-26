from datetime import timedelta

from django.test import TransactionTestCase

from medconnectapp.models import Appointment, Specialty
from medconnectapp.services import appointments as appointment_service
from medconnectapp.services.exceptions import BusinessRuleError
from medconnectapp.tests.helpers import (
    create_doctor,
    create_schedule,
    create_user,
    ensure_default_lookup_rows,
    future_vn_datetime,
    requires_real_row_locking,
    run_concurrently,
)


@requires_real_row_locking
class BookingConcurrencyTests(TransactionTestCase):
    def setUp(self):
        ensure_default_lookup_rows()
        self.specialty = Specialty.objects.create(name="Nội tổng quát")
        self.doctor_a = create_doctor(
            username="conc_doc_a", specialty=self.specialty, phone="0920000001"
        )
        self.doctor_b = create_doctor(
            username="conc_doc_b", specialty=self.specialty, phone="0920000002"
        )
        self.patient_a = create_user(
            username="conc_pat_a",
            phone="0920000003",
            with_patient_profile=True,
        )
        self.patient_b = create_user(
            username="conc_pat_b",
            phone="0920000004",
            with_patient_profile=True,
        )
        self.shift_start = future_vn_datetime(days_ahead=14, hour=8, minute=0)
        create_schedule(
            doctor=self.doctor_a, start_time=self.shift_start, hours=6, duration=30
        )
        create_schedule(
            doctor=self.doctor_b, start_time=self.shift_start, hours=6, duration=30
        )
        self.slot_start = self.shift_start + timedelta(hours=1)

    def test_concurrent_same_doctor_two_patients_allows_only_one(self):
        outcomes = run_concurrently(
            [
                lambda: appointment_service.book_appointment(
                    patient=self.patient_a,
                    doctor=self.doctor_a,
                    start=self.slot_start,
                    reason="Patient A",
                ),
                lambda: appointment_service.book_appointment(
                    patient=self.patient_b,
                    doctor=self.doctor_a,
                    start=self.slot_start,
                    reason="Patient B",
                ),
            ]
        )

        successes = [val for ok, val in outcomes if ok]
        failures = [val for ok, val in outcomes if not ok]

        # Must never fail with DatabaseError/deadlock; failure must be BusinessRuleError
        for exc in failures:
            self.assertIsInstance(
                exc,
                BusinessRuleError,
                f"Expected BusinessRuleError, got {type(exc).__name__}: {exc}",
            )

        self.assertEqual(len(successes), 1, f"Unexpected outcomes: {outcomes}")
        self.assertEqual(len(failures), 1, f"Unexpected outcomes: {outcomes}")

        active_appts = list(
            Appointment.objects.filter(
                active=True,
                doctor=self.doctor_a,
                start=self.slot_start,
            )
        )
        self.assertEqual(len(active_appts), 1)
        self.assertEqual(active_appts[0].pk, successes[0].pk)

    def test_concurrent_same_patient_two_doctors_allows_only_one(self):
        outcomes = run_concurrently(
            [
                lambda: appointment_service.book_appointment(
                    patient=self.patient_a,
                    doctor=self.doctor_a,
                    start=self.slot_start,
                    reason="Doctor A",
                ),
                lambda: appointment_service.book_appointment(
                    patient=self.patient_a,
                    doctor=self.doctor_b,
                    start=self.slot_start,
                    reason="Doctor B",
                ),
            ]
        )

        successes = [val for ok, val in outcomes if ok]
        failures = [val for ok, val in outcomes if not ok]

        for exc in failures:
            self.assertIsInstance(
                exc,
                BusinessRuleError,
                f"Expected BusinessRuleError, got {type(exc).__name__}: {exc}",
            )

        self.assertEqual(len(successes), 1, f"Unexpected outcomes: {outcomes}")
        self.assertEqual(len(failures), 1, f"Unexpected outcomes: {outcomes}")

        active_appts = list(
            Appointment.objects.filter(
                active=True,
                user=self.patient_a,
                start=self.slot_start,
            )
        )
        self.assertEqual(len(active_appts), 1)
        self.assertEqual(active_appts[0].pk, successes[0].pk)

    def test_concurrent_independent_bookings_both_succeed(self):
        outcomes = run_concurrently(
            [
                lambda: appointment_service.book_appointment(
                    patient=self.patient_a,
                    doctor=self.doctor_a,
                    start=self.slot_start,
                    reason="Independent 1",
                ),
                lambda: appointment_service.book_appointment(
                    patient=self.patient_b,
                    doctor=self.doctor_b,
                    start=self.slot_start,
                    reason="Independent 2",
                ),
            ]
        )

        failures = [val for ok, val in outcomes if not ok]
        self.assertEqual(failures, [], f"Independent bookings failed: {failures}")
        successes = [val for ok, val in outcomes if ok]
        self.assertEqual(len(successes), 2)
        self.assertEqual(Appointment.objects.filter(active=True).count(), 2)
