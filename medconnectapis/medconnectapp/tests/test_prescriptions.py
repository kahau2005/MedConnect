from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db.models import Sum
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from medconnectapp.models import (
    Appointment,
    Prescription,
    PrescriptionDetail,
    Specialty,
)
from medconnectapp.services import prescriptions as prescription_service
from medconnectapp.services.exceptions import (
    BusinessRuleError,
    InsufficientStockError,
    InvalidStateTransitionError,
)
from medconnectapp.tests.helpers import (
    DUMMY_CACHES,
    TEST_STORAGES,
    create_appointment,
    create_doctor,
    create_medicine,
    create_user,
    ensure_default_lookup_rows,
)


class PrescriptionServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="rx_doc", specialty=cls.specialty, phone="0930000001"
        )
        cls.patient = create_user(
            username="rx_pat", phone="0930000002", with_patient_profile=True
        )

    def setUp(self):
        self.appointment = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.prescription = prescription_service.create_prescription(
            appointment=self.appointment
        )
        self.medicine = create_medicine(
            name="Amoxicillin 500mg",
            stock=20,
            unit_price=Decimal("12500.00"),
        )

    def test_add_medicine_decrements_stock_and_snapshots_unit_price(self):
        detail = prescription_service.add_prescription_detail(
            prescription=self.prescription,
            medicine=self.medicine,
            quantity=6,
            dose=2,
            frequency=3,
            duration_day=5,
            instruction=PrescriptionDetail.Instruction.AFTER_MEAL,
        )
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 14)
        self.assertEqual(detail.unit_price, Decimal("12500.00"))
        self.assertEqual(detail.quantity, 6)
        self.assertTrue(detail.active)

        # Updating medicine price afterwards must not alter already-prescribed price
        self.medicine.unit_price = Decimal("99000.00")
        self.medicine.save(update_fields=["unit_price"])
        detail.refresh_from_db()
        self.assertEqual(detail.unit_price, Decimal("12500.00"))

    def test_add_medicine_exact_stock_allowed_leaving_zero(self):
        med = create_medicine(name="ExactStock", stock=5)
        detail = prescription_service.add_prescription_detail(
            prescription=self.prescription,
            medicine=med,
            quantity=5,
            dose=1,
            frequency=1,
            duration_day=5,
        )
        med.refresh_from_db()
        self.assertEqual(med.stock, 0)
        self.assertEqual(detail.quantity, 5)

    def test_add_medicine_insufficient_stock_rejected_without_side_effects(self):
        with self.assertRaises(InsufficientStockError):
            prescription_service.add_prescription_detail(
                prescription=self.prescription,
                medicine=self.medicine,
                quantity=21,
                dose=1,
                frequency=1,
                duration_day=1,
            )
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 20)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)

    def test_add_expired_medicine_rejected(self):
        expired_med = create_medicine(
            name="ExpiredMed",
            stock=10,
            expired=timezone.localdate() - timedelta(days=1),
        )
        with self.assertRaises(BusinessRuleError):
            prescription_service.add_prescription_detail(
                prescription=self.prescription,
                medicine=expired_med,
                quantity=2,
                dose=1,
                frequency=1,
                duration_day=1,
            )
        expired_med.refresh_from_db()
        self.assertEqual(expired_med.stock, 10)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)

    def test_add_inactive_medicine_rejected(self):
        inactive_med = create_medicine(name="InactiveMed", stock=10, active=False)
        with self.assertRaises(BusinessRuleError):
            prescription_service.add_prescription_detail(
                prescription=self.prescription,
                medicine=inactive_med,
                quantity=2,
                dose=1,
                frequency=1,
                duration_day=1,
            )
        inactive_med.refresh_from_db()
        self.assertEqual(inactive_med.stock, 10)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)

    def test_add_medicine_rejected_when_appointment_not_pending(self):
        for non_pending in (
            Appointment.AppointmentStatus.SCHEDULED,
            Appointment.AppointmentStatus.COMPLETED,
            Appointment.AppointmentStatus.CANCELED,
        ):
            Appointment.objects.filter(pk=self.appointment.pk).update(status=non_pending)
            with self.assertRaises(InvalidStateTransitionError):
                prescription_service.add_prescription_detail(
                    prescription=self.prescription,
                    medicine=self.medicine,
                    quantity=2,
                    dose=1,
                    frequency=1,
                    duration_day=1,
                )
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 20)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)

    def test_remove_detail_soft_deletes_and_restores_stock_once(self):
        detail = prescription_service.add_prescription_detail(
            prescription=self.prescription,
            medicine=self.medicine,
            quantity=8,
            dose=1,
            frequency=2,
            duration_day=4,
        )
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 12)

        first = prescription_service.remove_prescription_detail(detail=detail)
        self.assertTrue(first)

        # Record must still exist in DB with active=False (soft delete, not hard delete)
        db_detail = PrescriptionDetail.objects.get(pk=detail.pk)
        self.assertFalse(db_detail.active)
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 20)

        # Deleting again must NOT restore stock a second time
        second = prescription_service.remove_prescription_detail(detail=detail)
        self.assertFalse(second)
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 20)

    def test_remove_detail_rejected_when_appointment_completed(self):
        detail = prescription_service.add_prescription_detail(
            prescription=self.prescription,
            medicine=self.medicine,
            quantity=4,
            dose=1,
            frequency=1,
            duration_day=4,
        )
        Appointment.objects.filter(pk=self.appointment.pk).update(
            status=Appointment.AppointmentStatus.COMPLETED
        )

        with self.assertRaises(InvalidStateTransitionError):
            prescription_service.remove_prescription_detail(detail=detail)

        detail.refresh_from_db()
        self.medicine.refresh_from_db()
        self.assertTrue(detail.active)
        self.assertEqual(self.medicine.stock, 16)

    def test_transaction_rollback_restores_stock_if_detail_creation_fails(self):
        initial_stock = self.medicine.stock
        with patch.object(
            PrescriptionDetail.objects,
            "create",
            side_effect=RuntimeError("Simulated DB failure after stock deduction"),
        ):
            with self.assertRaises(RuntimeError):
                prescription_service.add_prescription_detail(
                    prescription=self.prescription,
                    medicine=self.medicine,
                    quantity=7,
                    dose=1,
                    frequency=1,
                    duration_day=7,
                )

        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, initial_stock)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class PrescriptionAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="rx_api_doc", specialty=cls.specialty, phone="0931000001"
        )
        cls.patient = create_user(
            username="rx_api_pat", phone="0931000002", with_patient_profile=True
        )

    def setUp(self):
        self.appointment = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.prescription = Prescription.objects.create(appointment=self.appointment)
        self.medicine = create_medicine(
            name="Ibuprofen 400mg",
            stock=15,
            unit_price=Decimal("8000.00"),
        )
        self.client.force_authenticate(user=self.doctor.user)

    def test_missing_medicine_returns_400_not_500(self):
        res = self.client.post(
            f"/prescriptions/{self.prescription.pk}/details/",
            {
                "quantity": 2,
                "dose": 1,
                "frequency": 2,
                "duration_day": 1,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.data)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 15)

    def test_invalid_numeric_fields_rejected_with_400_and_stock_unchanged(self):
        invalid_payloads = [
            {"medicine": self.medicine.pk, "quantity": 0, "dose": 1, "frequency": 1, "duration_day": 1},
            {"medicine": self.medicine.pk, "quantity": -2, "dose": 1, "frequency": 1, "duration_day": 1},
            {"medicine": self.medicine.pk, "quantity": 2, "dose": 0, "frequency": 1, "duration_day": 1},
            {"medicine": self.medicine.pk, "quantity": 2, "dose": 1, "frequency": 0, "duration_day": 1},
            {"medicine": self.medicine.pk, "quantity": 2, "dose": 1, "frequency": 1, "duration_day": 0},
            {"medicine": self.medicine.pk, "quantity": 2, "dose": -1, "frequency": 1, "duration_day": 1},
        ]
        for payload in invalid_payloads:
            res = self.client.post(
                f"/prescriptions/{self.prescription.pk}/details/",
                payload,
                format="json",
            )
            self.assertEqual(res.status_code, 400, f"Expected 400 for {payload}, got {res.status_code}")

        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 15)
        self.assertEqual(PrescriptionDetail.objects.count(), 0)

    def test_inactive_medicine_via_api_returns_400(self):
        inactive_med = create_medicine(name="HiddenMed", stock=10, active=False)
        res = self.client.post(
            f"/prescriptions/{self.prescription.pk}/details/",
            {
                "medicine": inactive_med.pk,
                "quantity": 1,
                "dose": 1,
                "frequency": 1,
                "duration_day": 1,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        inactive_med.refresh_from_db()
        self.assertEqual(inactive_med.stock, 10)

    def test_add_and_soft_delete_detail_via_api_ignores_forged_unit_price(self):
        res = self.client.post(
            f"/prescriptions/{self.prescription.pk}/details/",
            {
                "medicine": self.medicine.pk,
                "quantity": 5,
                "dose": 1,
                "frequency": 2,
                "duration_day": 3,
                "unit_price": "1.00",
                "instruction": PrescriptionDetail.Instruction.BEFORE_MEAL,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.data)
        detail_id = res.data["id"]
        detail = PrescriptionDetail.objects.get(pk=detail_id)
        self.assertEqual(detail.unit_price, Decimal("8000.00"))
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 10)

        # Delete via API -> soft delete + stock restored
        del_res = self.client.delete(f"/prescription-details/{detail_id}/")
        self.assertEqual(del_res.status_code, 204)
        detail.refresh_from_db()
        self.assertFalse(detail.active)
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 15)

        # Second delete -> 404 (not found in active queryset) and stock not double-restored
        del_res_2 = self.client.delete(f"/prescription-details/{detail_id}/")
        self.assertEqual(del_res_2.status_code, 404)
        self.medicine.refresh_from_db()
        self.assertEqual(self.medicine.stock, 15)

        total_active_qty = (
            PrescriptionDetail.objects.filter(active=True).aggregate(
                total=Sum("quantity")
            )["total"]
            or 0
        )
        self.assertEqual(total_active_qty, 0)
