from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from medconnectapp.models import Appointment, Specialty
from medconnectapp.services import appointments as appointment_service
from medconnectapp.services.exceptions import BusinessRuleError
from medconnectapp.tests.helpers import (
    DUMMY_CACHES,
    TEST_STORAGES,
    create_appointment,
    create_doctor,
    create_schedule,
    create_user,
    ensure_default_lookup_rows,
    future_vn_datetime,
)


class BookingBusinessRulesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Tim mạch")
        cls.doctor = create_doctor(
            username="book_doc_1", specialty=cls.specialty, phone="0910000001"
        )
        cls.doctor_2 = create_doctor(
            username="book_doc_2", specialty=cls.specialty, phone="0910000002"
        )
        cls.patient = create_user(
            username="book_pat_1",
            phone="0910000003",
            with_patient_profile=True,
        )
        cls.patient_no_profile = create_user(
            username="book_pat_noprof",
            phone="0910000004",
            with_patient_profile=False,
        )
        cls.shift_start = future_vn_datetime(days_ahead=7, hour=8, minute=0)
        # Shift: 08:00 - 12:00, duration 30 min
        cls.schedule = create_schedule(
            doctor=cls.doctor,
            start_time=cls.shift_start,
            hours=4,
            duration=30,
        )

    def test_valid_booking_within_doctor_shift_computes_end_from_duration(self):
        start = self.shift_start + timedelta(hours=1)  # 09:00
        appt = appointment_service.book_appointment(
            patient=self.patient,
            doctor=self.doctor,
            start=start,
            reason="Đau ngực nhẹ",
        )
        self.assertEqual(appt.user, self.patient)
        self.assertEqual(appt.doctor, self.doctor)
        self.assertEqual(appt.status, Appointment.AppointmentStatus.SCHEDULED)
        self.assertEqual(appt.start, start)
        self.assertEqual(appt.end, start + timedelta(minutes=30))
        self.assertEqual(appt.reason, "Đau ngực nhẹ")

    def test_valid_booking_fitting_exact_end_of_shift(self):
        # 11:30 - 12:00 fits inside 08:00 - 12:00
        start = self.shift_start + timedelta(hours=3, minutes=30)
        appt = appointment_service.book_appointment(
            patient=self.patient,
            doctor=self.doctor,
            start=start,
        )
        self.assertEqual(appt.end, self.shift_start + timedelta(hours=4))

    def test_reject_booking_in_the_past(self):
        past_shift = timezone.now() - timedelta(hours=3)
        create_schedule(
            doctor=self.doctor_2, start_time=past_shift, hours=6, duration=30
        )
        past_start = timezone.now() - timedelta(minutes=10)
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient,
                doctor=self.doctor_2,
                start=past_start,
            )
        self.assertEqual(Appointment.objects.count(), 0)

    def test_reject_booking_outside_doctor_schedule(self):
        # Before shift starts (07:30) and after shift ends (12:00)
        for bad_start in (
            self.shift_start - timedelta(minutes=30),
            self.shift_start + timedelta(hours=4),
            self.shift_start + timedelta(hours=5),
        ):
            with self.assertRaises(BusinessRuleError):
                appointment_service.book_appointment(
                    patient=self.patient,
                    doctor=self.doctor,
                    start=bad_start,
                )
        self.assertEqual(Appointment.objects.count(), 0)

    def test_reject_booking_starting_in_shift_but_ending_past_shift(self):
        # Shift ends at 12:00, duration 30 min -> starting at 11:45 ends at 12:15
        start = self.shift_start + timedelta(hours=3, minutes=45)
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient,
                doctor=self.doctor,
                start=start,
            )
        self.assertEqual(Appointment.objects.count(), 0)

    def test_reject_booking_when_inactive_schedule_only(self):
        create_schedule(
            doctor=self.doctor_2,
            start_time=self.shift_start,
            hours=4,
            duration=30,
            active=False,
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient,
                doctor=self.doctor_2,
                start=self.shift_start + timedelta(hours=1),
            )
        self.assertEqual(Appointment.objects.count(), 0)

    def test_reject_booking_when_patient_has_no_profile(self):
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_no_profile,
                doctor=self.doctor,
                start=self.shift_start + timedelta(hours=1),
            )
        self.assertEqual(Appointment.objects.count(), 0)

    def test_reject_doctor_booking_self(self):
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.doctor.user,
                doctor=self.doctor,
                start=self.shift_start + timedelta(hours=1),
            )
        self.assertEqual(Appointment.objects.count(), 0)

    def test_end_uses_matching_schedule_duration(self):
        # Doctor 2 has a 45-minute duration schedule
        create_schedule(
            doctor=self.doctor_2,
            start_time=self.shift_start,
            hours=4,
            duration=45,
        )
        start = self.shift_start + timedelta(hours=1)
        appt = appointment_service.book_appointment(
            patient=self.patient,
            doctor=self.doctor_2,
            start=start,
        )
        self.assertEqual(appt.end, start + timedelta(minutes=45))


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class BookingAPIPayloadProtectionTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Da liễu")
        cls.doctor = create_doctor(
            username="book_api_doc", specialty=cls.specialty, phone="0910000101"
        )
        cls.patient = create_user(
            username="book_api_pat",
            phone="0910000102",
            with_patient_profile=True,
        )
        cls.shift_start = future_vn_datetime(days_ahead=8, hour=8, minute=0)
        create_schedule(
            doctor=cls.doctor,
            start_time=cls.shift_start,
            hours=4,
            duration=20,
        )

    def test_client_cannot_override_end_or_status_on_booking(self):
        self.client.force_authenticate(user=self.patient)
        start = self.shift_start + timedelta(hours=1)
        forged_end = start + timedelta(hours=5)

        res = self.client.post(
            "/appointments/",
            {
                "doctor": self.doctor.pk,
                "start": start.isoformat(),
                "end": forged_end.isoformat(),
                "status": Appointment.AppointmentStatus.COMPLETED,
                "reason": "Kiểm tra da",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        appt = Appointment.objects.get(pk=res.data["id"])
        self.assertEqual(appt.status, Appointment.AppointmentStatus.SCHEDULED)
        self.assertEqual(appt.end, start + timedelta(minutes=20))
        self.assertNotEqual(appt.end, forged_end)


class BookingOverlapDetectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội khoa")
        cls.doctor_a = create_doctor(
            username="ov_doc_a", specialty=cls.specialty, phone="0911000001"
        )
        cls.doctor_b = create_doctor(
            username="ov_doc_b", specialty=cls.specialty, phone="0911000002"
        )
        cls.patient_a = create_user(
            username="ov_pat_a",
            phone="0911000003",
            with_patient_profile=True,
        )
        cls.patient_b = create_user(
            username="ov_pat_b",
            phone="0911000004",
            with_patient_profile=True,
        )
        cls.base_day = future_vn_datetime(days_ahead=12, hour=8, minute=0)

    def _at(self, hour: int, minute: int = 0):
        return self.base_day.replace(hour=hour, minute=minute)

    def test_same_doctor_two_patients_same_start_rejected(self):
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(9, 0),
            )
        self.assertEqual(Appointment.objects.count(), 1)

    def test_same_patient_two_doctors_same_start_rejected(self):
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        create_schedule(
            doctor=self.doctor_b, start_time=self._at(8), hours=6, duration=30
        )
        appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_a,
                doctor=self.doctor_b,
                start=self._at(9, 0),
            )
        self.assertEqual(Appointment.objects.count(), 1)

    def test_regression_60min_appt_blocks_nested_15min_appt_for_same_patient(self):
        """Regression: Appt A (09:00-10:00, 60m) with Doctor A blocks
        Appt B (09:30-09:45, 15m) with Doctor B for the same patient."""
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=60
        )
        create_schedule(
            doctor=self.doctor_b, start_time=self._at(8), hours=6, duration=15
        )
        appt_a = appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
        )
        self.assertEqual(appt_a.end, self._at(10, 0))

        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_a,
                doctor=self.doctor_b,
                start=self._at(9, 30),
            )
        self.assertEqual(Appointment.objects.count(), 1)

    def test_new_appointment_strictly_inside_existing_appointment_rejected(self):
        # Existing: 09:00 - 10:00 (Doctor A, Patient A)
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
            duration_minutes=60,
        )
        # New: 09:15 - 09:45 (Doctor A, Patient B)
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(9, 15),
            )

    def test_new_appointment_completely_covering_existing_appointment_rejected(self):
        # Existing: 09:15 - 09:45 (Doctor A, Patient A)
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 15),
            duration_minutes=30,
        )
        # New: 09:00 - 10:00 (Doctor A, Patient B)
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=60
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(9, 0),
            )

        # Also check covering for same patient across different doctors
        create_schedule(
            doctor=self.doctor_b, start_time=self._at(8), hours=6, duration=60
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_a,
                doctor=self.doctor_b,
                start=self._at(9, 0),
            )

    def test_partial_overlap_before_and_after_rejected(self):
        # Existing: 09:00 - 09:45
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
            duration_minutes=45,
        )
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        # Overlap tail of new with head of old: 08:45 - 09:15
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(8, 45),
            )
        # Overlap head of new with tail of old: 09:30 - 10:00
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(9, 30),
            )

    def test_adjacent_boundary_appointments_are_allowed(self):
        # Existing: 09:30 - 10:00
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        existing = appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 30),
        )
        self.assertEqual(existing.end, self._at(10, 0))

        # Starts exactly when existing ends: 10:00 - 10:30
        after = appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(10, 0),
        )
        self.assertEqual(after.start, existing.end)

        # Ends exactly when existing starts: 09:00 - 09:30
        before = appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
        )
        self.assertEqual(before.end, existing.start)
        self.assertEqual(Appointment.objects.count(), 3)

    def test_canceled_or_inactive_appointment_does_not_block_booking(self):
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        # Canceled at 09:00 - 09:30
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
            duration_minutes=30,
            status=Appointment.AppointmentStatus.CANCELED,
            active=True,
        )
        # Inactive SCHEDULED at 10:00 - 10:30
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(10, 0),
            duration_minutes=30,
            status=Appointment.AppointmentStatus.SCHEDULED,
            active=False,
        )

        appt_1 = appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
        )
        appt_2 = appointment_service.book_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(10, 0),
        )
        self.assertEqual(appt_1.status, Appointment.AppointmentStatus.SCHEDULED)
        self.assertEqual(appt_2.status, Appointment.AppointmentStatus.SCHEDULED)

    def test_scheduled_and_pending_both_block_overlapping_booking(self):
        create_schedule(
            doctor=self.doctor_a, start_time=self._at(8), hours=6, duration=30
        )
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(9, 0),
            duration_minutes=30,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            start=self._at(10, 0),
            duration_minutes=30,
            status=Appointment.AppointmentStatus.PENDING,
        )

        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(9, 15),
            )
        with self.assertRaises(BusinessRuleError):
            appointment_service.book_appointment(
                patient=self.patient_b,
                doctor=self.doctor_a,
                start=self._at(10, 15),
            )
        self.assertEqual(Appointment.objects.count(), 2)
