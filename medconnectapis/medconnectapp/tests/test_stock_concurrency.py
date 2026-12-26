from decimal import Decimal

from django.db.models import Sum
from django.test import TransactionTestCase

from medconnectapp.models import (
    Appointment,
    Prescription,
    PrescriptionDetail,
    Specialty,
)
from medconnectapp.services import prescriptions as prescription_service
from medconnectapp.services.exceptions import InsufficientStockError
from medconnectapp.tests.helpers import (
    create_appointment,
    create_doctor,
    create_medicine,
    create_user,
    ensure_default_lookup_rows,
    requires_real_row_locking,
    run_concurrently,
)


@requires_real_row_locking
class StockConcurrencyTests(TransactionTestCase):
    def setUp(self):
        ensure_default_lookup_rows()
        self.specialty = Specialty.objects.create(name="Nội tổng quát")
        self.doctor = create_doctor(
            username="stk_doc", specialty=self.specialty, phone="0940000001"
        )
        self.patient_a = create_user(
            username="stk_pat_a", phone="0940000002", with_patient_profile=True
        )
        self.patient_b = create_user(
            username="stk_pat_b", phone="0940000003", with_patient_profile=True
        )
        self.appt_a = create_appointment(
            patient=self.patient_a,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.appt_b = create_appointment(
            patient=self.patient_b,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.prescription_a = Prescription.objects.create(appointment=self.appt_a)
        self.prescription_b = Prescription.objects.create(appointment=self.appt_b)

    def test_concurrent_oversubscribed_stock_deduction_allows_only_one(self):
        """Regression: initial stock=10, two concurrent requests each prescribing 7.
        Only one succeeds, the other gets InsufficientStockError, final stock=3,
        never negative, total prescribed quantity=7."""
        medicine = create_medicine(
            name="ConcurrentMed",
            stock=10,
            unit_price=Decimal("20000.00"),
        )

        outcomes = run_concurrently(
            [
                lambda: prescription_service.add_prescription_detail(
                    prescription=self.prescription_a,
                    medicine=medicine,
                    quantity=7,
                    dose=1,
                    frequency=1,
                    duration_day=7,
                ),
                lambda: prescription_service.add_prescription_detail(
                    prescription=self.prescription_b,
                    medicine=medicine,
                    quantity=7,
                    dose=1,
                    frequency=1,
                    duration_day=7,
                ),
            ]
        )

        successes = [val for ok, val in outcomes if ok]
        failures = [val for ok, val in outcomes if not ok]

        for exc in failures:
            self.assertIsInstance(
                exc,
                InsufficientStockError,
                f"Expected InsufficientStockError, got {type(exc).__name__}: {exc}",
            )

        self.assertEqual(len(successes), 1, f"Unexpected outcomes: {outcomes}")
        self.assertEqual(len(failures), 1, f"Unexpected outcomes: {outcomes}")

        medicine.refresh_from_db()
        self.assertEqual(medicine.stock, 3)
        self.assertGreaterEqual(medicine.stock, 0)

        details = PrescriptionDetail.objects.filter(medicine=medicine, active=True)
        self.assertEqual(details.count(), 1)
        self.assertEqual(details.aggregate(total=Sum("quantity"))["total"], 7)

    def test_concurrent_stock_deduction_within_total_capacity_both_succeed(self):
        medicine = create_medicine(name="EnoughStockMed", stock=10)

        outcomes = run_concurrently(
            [
                lambda: prescription_service.add_prescription_detail(
                    prescription=self.prescription_a,
                    medicine=medicine,
                    quantity=4,
                    dose=1,
                    frequency=1,
                    duration_day=4,
                ),
                lambda: prescription_service.add_prescription_detail(
                    prescription=self.prescription_b,
                    medicine=medicine,
                    quantity=6,
                    dose=1,
                    frequency=1,
                    duration_day=6,
                ),
            ]
        )

        failures = [val for ok, val in outcomes if not ok]
        self.assertEqual(failures, [], f"Expected both deductions to succeed: {failures}")

        medicine.refresh_from_db()
        self.assertEqual(medicine.stock, 0)

        details = PrescriptionDetail.objects.filter(medicine=medicine, active=True)
        self.assertEqual(details.count(), 2)
        self.assertEqual(details.aggregate(total=Sum("quantity"))["total"], 10)

    def test_concurrent_restore_same_detail_restores_stock_only_once(self):
        medicine = create_medicine(name="RestoreRaceMed", stock=10)
        detail = prescription_service.add_prescription_detail(
            prescription=self.prescription_a,
            medicine=medicine,
            quantity=6,
            dose=1,
            frequency=1,
            duration_day=6,
        )
        medicine.refresh_from_db()
        self.assertEqual(medicine.stock, 4)

        # Load two separate instances of the same PrescriptionDetail
        detail_copy_1 = PrescriptionDetail.objects.select_related("prescription").get(
            pk=detail.pk
        )
        detail_copy_2 = PrescriptionDetail.objects.select_related("prescription").get(
            pk=detail.pk
        )

        outcomes = run_concurrently(
            [
                lambda: prescription_service.remove_prescription_detail(
                    detail=detail_copy_1
                ),
                lambda: prescription_service.remove_prescription_detail(
                    detail=detail_copy_2
                ),
            ]
        )

        failures = [val for ok, val in outcomes if not ok]
        self.assertEqual(failures, [], f"Unexpected failure in restore race: {failures}")

        results = sorted(val for ok, val in outcomes if ok)
        self.assertEqual(results, [False, True])

        medicine.refresh_from_db()
        self.assertEqual(medicine.stock, 10)
        self.assertFalse(PrescriptionDetail.objects.get(pk=detail.pk).active)
