from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APITestCase

from medconnectapp.models import (
    Appointment,
    AppointmentService,
    Disease,
    Payment,
    Prescription,
    PrescriptionDetail,
    Specialty,
    TestResult,
    User,
)
from medconnectapp.services import appointments as appointment_service
from medconnectapp.services import prescriptions as prescription_service
from medconnectapp.services import state_machine
from medconnectapp.services.exceptions import (
    BusinessRuleError,
    InvalidStateTransitionError,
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


class StateMachineUnitTests(TestCase):
    def test_payment_transition_validator_allows_valid_and_rejects_invalid(self):
        self.assertEqual(
            state_machine.validate_payment_transition(
                Payment.PaymentStatus.PENDING, Payment.PaymentStatus.PAID
            ),
            Payment.PaymentStatus.PAID,
        )
        self.assertEqual(
            state_machine.validate_payment_transition(
                Payment.PaymentStatus.PENDING, Payment.PaymentStatus.FAILED
            ),
            Payment.PaymentStatus.FAILED,
        )
        self.assertEqual(
            state_machine.validate_payment_transition(
                Payment.PaymentStatus.FAILED, Payment.PaymentStatus.PENDING
            ),
            Payment.PaymentStatus.PENDING,
        )
        self.assertEqual(
            state_machine.validate_payment_transition(
                Payment.PaymentStatus.FAILED, Payment.PaymentStatus.PAID
            ),
            Payment.PaymentStatus.PAID,
        )

        for current, target in (
            (Payment.PaymentStatus.PAID, Payment.PaymentStatus.PAID),
            (Payment.PaymentStatus.PAID, Payment.PaymentStatus.PENDING),
            (Payment.PaymentStatus.PAID, Payment.PaymentStatus.FAILED),
            (Payment.PaymentStatus.PENDING, Payment.PaymentStatus.PENDING),
            (Payment.PaymentStatus.FAILED, Payment.PaymentStatus.FAILED),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                state_machine.validate_payment_transition(current, target)

    def test_prescription_transition_validator_allows_valid_and_rejects_invalid(self):
        self.assertEqual(
            state_machine.validate_prescription_transition(
                Prescription.PrescriptionStatus.PENDING,
                Prescription.PrescriptionStatus.PAID,
            ),
            Prescription.PrescriptionStatus.PAID,
        )
        self.assertEqual(
            state_machine.validate_prescription_transition(
                Prescription.PrescriptionStatus.PAID,
                Prescription.PrescriptionStatus.DISPENSED,
            ),
            Prescription.PrescriptionStatus.DISPENSED,
        )

        for current, target in (
            (
                Prescription.PrescriptionStatus.PENDING,
                Prescription.PrescriptionStatus.DISPENSED,
            ),
            (
                Prescription.PrescriptionStatus.PAID,
                Prescription.PrescriptionStatus.PENDING,
            ),
            (
                Prescription.PrescriptionStatus.DISPENSED,
                Prescription.PrescriptionStatus.PAID,
            ),
            (
                Prescription.PrescriptionStatus.DISPENSED,
                Prescription.PrescriptionStatus.PENDING,
            ),
        ):
            with self.assertRaises(InvalidStateTransitionError):
                state_machine.validate_prescription_transition(current, target)

    def test_appointment_completed_only_allowed_with_system_flag(self):
        with self.assertRaises(InvalidStateTransitionError):
            state_machine.validate_appointment_transition(
                Appointment.AppointmentStatus.PENDING,
                Appointment.AppointmentStatus.COMPLETED,
                actor_role=User.UserRole.DOCTOR,
                allow_system_complete=False,
            )

        self.assertEqual(
            state_machine.validate_appointment_transition(
                Appointment.AppointmentStatus.PENDING,
                Appointment.AppointmentStatus.COMPLETED,
                allow_system_complete=True,
            ),
            Appointment.AppointmentStatus.COMPLETED,
        )


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class AppointmentTransitionAndAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.disease_1, _ = ensure_default_lookup_rows()
        cls.disease_2 = Disease.objects.create(name="Viêm họng")
        cls.specialty = Specialty.objects.create(name="Tai mũi họng")
        cls.doctor = create_doctor(
            username="st_doc", specialty=cls.specialty, phone="0950000001"
        )
        cls.patient = create_user(
            username="st_pat", phone="0950000002", with_patient_profile=True
        )

    def test_doctor_transitions_scheduled_to_pending(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        self.client.force_authenticate(user=self.doctor.user)
        res = self.client.patch(
            f"/appointments/{appt.pk}/",
            {"status": Appointment.AppointmentStatus.PENDING},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)

    def test_patient_cancels_scheduled_appointment(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        self.client.force_authenticate(user=self.patient)
        res = self.client.patch(
            f"/appointments/{appt.pk}/",
            {"status": Appointment.AppointmentStatus.CANCELED},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.CANCELED)

    def test_patient_cannot_move_to_pending_or_cancel_pending_appointment(self):
        scheduled = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        pending = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.client.force_authenticate(user=self.patient)

        res_pending = self.client.patch(
            f"/appointments/{scheduled.pk}/",
            {"status": Appointment.AppointmentStatus.PENDING},
            format="json",
        )
        self.assertEqual(res_pending.status_code, 400)
        scheduled.refresh_from_db()
        self.assertEqual(scheduled.status, Appointment.AppointmentStatus.SCHEDULED)

        res_cancel_pending = self.client.patch(
            f"/appointments/{pending.pk}/",
            {"status": Appointment.AppointmentStatus.CANCELED},
            format="json",
        )
        self.assertEqual(res_cancel_pending.status_code, 400)
        pending.refresh_from_db()
        self.assertEqual(pending.status, Appointment.AppointmentStatus.PENDING)

    def test_cannot_set_completed_via_patch_api_for_doctor_or_patient(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        for actor in (self.doctor.user, self.patient):
            self.client.force_authenticate(user=actor)
            res = self.client.patch(
                f"/appointments/{appt.pk}/",
                {"status": Appointment.AppointmentStatus.COMPLETED},
                format="json",
            )
            self.assertEqual(res.status_code, 400)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)

    def test_cannot_revert_canceled_or_completed_appointment(self):
        canceled = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.CANCELED,
        )
        completed = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.COMPLETED,
        )
        self.client.force_authenticate(user=self.doctor.user)

        for target in (
            Appointment.AppointmentStatus.SCHEDULED,
            Appointment.AppointmentStatus.PENDING,
        ):
            res_canceled = self.client.patch(
                f"/appointments/{canceled.pk}/",
                {"status": target},
                format="json",
            )
            self.assertEqual(res_canceled.status_code, 400)

            res_completed = self.client.patch(
                f"/appointments/{completed.pk}/",
                {"status": target},
                format="json",
            )
            self.assertEqual(res_completed.status_code, 400)

        # Also cannot cancel a COMPLETED appointment
        res_cancel_completed = self.client.patch(
            f"/appointments/{completed.pk}/",
            {"status": Appointment.AppointmentStatus.CANCELED},
            format="json",
        )
        self.assertEqual(res_cancel_completed.status_code, 400)

        canceled.refresh_from_db()
        completed.refresh_from_db()
        self.assertEqual(canceled.status, Appointment.AppointmentStatus.CANCELED)
        self.assertEqual(completed.status, Appointment.AppointmentStatus.COMPLETED)

    def test_patient_cannot_update_symptoms_or_diagnosis(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            symptoms="Ho nhẹ",
            diagnosis=self.disease_1,
        )
        self.client.force_authenticate(user=self.patient)

        res_symptoms = self.client.patch(
            f"/appointments/{appt.pk}/",
            {"symptoms": "Tự sửa triệu chứng"},
            format="json",
        )
        self.assertEqual(res_symptoms.status_code, 400)

        res_diagnosis = self.client.patch(
            f"/appointments/{appt.pk}/",
            {"diagnosis": self.disease_2.pk},
            format="json",
        )
        self.assertEqual(res_diagnosis.status_code, 400)

        appt.refresh_from_db()
        self.assertEqual(appt.symptoms, "Ho nhẹ")
        self.assertEqual(appt.diagnosis_id, self.disease_1.pk)

    def test_partial_update_preserves_omitted_fields(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
            reason="Khám định kỳ",
            symptoms="Sốt nhẹ",
            diagnosis=self.disease_2,
        )
        self.client.force_authenticate(user=self.doctor.user)

        # Send only status -> symptoms, diagnosis, reason must remain intact
        res = self.client.patch(
            f"/appointments/{appt.pk}/",
            {"status": Appointment.AppointmentStatus.PENDING},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)
        self.assertEqual(appt.symptoms, "Sốt nhẹ")
        self.assertEqual(appt.diagnosis_id, self.disease_2.pk)
        self.assertEqual(appt.reason, "Khám định kỳ")

        # Send only symptoms -> status, diagnosis, reason must remain intact
        res_2 = self.client.patch(
            f"/appointments/{appt.pk}/",
            {"symptoms": "Đau họng và ho"},
            format="json",
        )
        self.assertEqual(res_2.status_code, 200, res_2.data)
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)
        self.assertEqual(appt.symptoms, "Đau họng và ho")
        self.assertEqual(appt.diagnosis_id, self.disease_2.pk)
        self.assertEqual(appt.reason, "Khám định kỳ")


class OptimisticConcurrencyAndStaleInstanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.disease_1, _ = ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="opt_doc", specialty=cls.specialty, phone="0951000001"
        )
        cls.patient = create_user(
            username="opt_pat", phone="0951000002", with_patient_profile=True
        )
        cls.service = create_service(name="Xét nghiệm máu", price=Decimal("100000.00"))
        cls.medicine = create_medicine(name="Vitamin C", stock=20)

    def test_stale_patient_cancel_after_doctor_starts_appointment_is_rejected(self):
        """Regression: two stale SCHEDULED instances; doctor moves to PENDING,
        then patient tries to cancel using the stale SCHEDULED instance."""
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        instance_for_doctor = Appointment.objects.get(pk=appt.pk)
        instance_for_patient = Appointment.objects.get(pk=appt.pk)

        appointment_service.update_appointment(
            appointment=instance_for_doctor,
            actor=self.doctor.user,
            new_status=Appointment.AppointmentStatus.PENDING,
        )

        # Patient's in-memory instance still holds SCHEDULED
        self.assertEqual(
            instance_for_patient.status, Appointment.AppointmentStatus.SCHEDULED
        )
        with self.assertRaises(InvalidStateTransitionError):
            appointment_service.update_appointment(
                appointment=instance_for_patient,
                actor=self.patient,
                new_status=Appointment.AppointmentStatus.CANCELED,
            )

        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.PENDING)

    def test_stale_doctor_start_after_patient_cancels_is_rejected(self):
        """Reverse direction: patient cancels first, doctor's stale SCHEDULED
        instance attempting PENDING must be rejected."""
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        instance_for_patient = Appointment.objects.get(pk=appt.pk)
        instance_for_doctor = Appointment.objects.get(pk=appt.pk)

        appointment_service.update_appointment(
            appointment=instance_for_patient,
            actor=self.patient,
            new_status=Appointment.AppointmentStatus.CANCELED,
        )

        with self.assertRaises(InvalidStateTransitionError):
            appointment_service.update_appointment(
                appointment=instance_for_doctor,
                actor=self.doctor.user,
                new_status=Appointment.AppointmentStatus.PENDING,
                symptoms="Bệnh nhân đã hủy",
                has_symptoms=True,
            )

        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.AppointmentStatus.CANCELED)
        self.assertIsNone(appt.symptoms)

    def test_downstream_operations_reject_stale_pending_instance_after_db_change(self):
        """If DB status moves away from PENDING while in-memory objects still
        hold PENDING, adding services, creating prescriptions, adding/removing
        details, and creating test results must all be rejected."""
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        existing_appt_service = appointment_service.add_appointment_service(
            appointment=appt,
            service=self.service,
            quantity=1,
        )
        existing_prescription = prescription_service.create_prescription(
            appointment=appt
        )
        med = create_medicine(name="StaleCheckMed", stock=15)
        existing_detail = prescription_service.add_prescription_detail(
            prescription=existing_prescription,
            medicine=med,
            quantity=5,
            dose=1,
            frequency=1,
            duration_day=5,
        )
        med.refresh_from_db()
        self.assertEqual(med.stock, 10)

        # Keep stale in-memory references believing appointment is still PENDING
        stale_appt = Appointment.objects.get(pk=appt.pk)
        stale_appt_service = AppointmentService.objects.select_related(
            "appointment"
        ).get(pk=existing_appt_service.pk)
        stale_prescription = Prescription.objects.select_related("appointment").get(
            pk=existing_prescription.pk
        )
        stale_detail = PrescriptionDetail.objects.select_related(
            "prescription__appointment"
        ).get(pk=existing_detail.pk)

        # Transition DB row to COMPLETED out-of-band (e.g. payment completed)
        Appointment.objects.filter(pk=appt.pk).update(
            status=Appointment.AppointmentStatus.COMPLETED
        )

        self.assertEqual(stale_appt.status, Appointment.AppointmentStatus.PENDING)

        with self.assertRaises(InvalidStateTransitionError):
            appointment_service.add_appointment_service(
                appointment=stale_appt,
                service=self.service,
                quantity=2,
            )
        self.assertEqual(AppointmentService.objects.filter(appointment=appt).count(), 1)

        with self.assertRaises(InvalidStateTransitionError):
            appointment_service.update_appointment_service(
                appointment_service=stale_appt_service,
                quantity=3,
            )
        existing_appt_service.refresh_from_db()
        self.assertEqual(existing_appt_service.quantity, 1)

        with self.assertRaises(InvalidStateTransitionError):
            prescription_service.create_prescription(appointment=stale_appt)
        self.assertEqual(Prescription.objects.filter(appointment=appt).count(), 1)

        with self.assertRaises(InvalidStateTransitionError):
            prescription_service.add_prescription_detail(
                prescription=stale_prescription,
                medicine=med,
                quantity=2,
                dose=1,
                frequency=1,
                duration_day=2,
            )
        med.refresh_from_db()
        self.assertEqual(med.stock, 10)
        self.assertEqual(PrescriptionDetail.objects.count(), 1)

        with self.assertRaises(InvalidStateTransitionError):
            prescription_service.remove_prescription_detail(detail=stale_detail)
        med.refresh_from_db()
        existing_detail.refresh_from_db()
        self.assertEqual(med.stock, 10)
        self.assertTrue(existing_detail.active)

        with self.assertRaises(InvalidStateTransitionError):
            appointment_service.create_test_result(
                appointment_service=stale_appt_service,
                tested_by=self.doctor,
                result_type=TestResult.ResultType.BLOOD,
                conclusion="Bình thường",
            )
        self.assertEqual(TestResult.objects.count(), 0)

    def test_patient_cannot_update_symptoms_at_service_layer(self):
        appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        with self.assertRaises(BusinessRuleError):
            appointment_service.update_appointment(
                appointment=appt,
                actor=self.patient,
                symptoms="Unauthorized",
                has_symptoms=True,
            )
