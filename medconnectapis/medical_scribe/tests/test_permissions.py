from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase

from medconnectapp.models import Appointment, Specialty, User
from medconnectapp.tests.helpers import (
    create_appointment,
    create_doctor,
    create_user,
    ensure_default_lookup_rows,
)
from medical_scribe.models import ConsultationDraft, DraftGenerationRequest
from medical_scribe.permissions import (
    CanMutateScribeDraft,
    CanRequestScribeDraft,
    CanViewScribeObject,
    can_apply_draft,
    can_dismiss_draft,
    can_request_draft,
    can_view_draft,
    can_view_request,
)


def _create_draft(appointment, doctor_user, version_number: int, status: str):
    draft = ConsultationDraft.objects.create(
        appointment=appointment,
        created_by=doctor_user,
        version_number=version_number,
    )
    if status != ConsultationDraft.Status.READY:
        draft.status = status
        draft.save()
    return draft


class ScribePermissionPoliciesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor_a = create_doctor(
            username="scribe_p_doc_a", specialty=cls.specialty, phone="0973000001"
        )
        cls.doctor_b = create_doctor(
            username="scribe_p_doc_b", specialty=cls.specialty, phone="0973000002"
        )
        cls.patient = create_user(
            username="scribe_p_pat", phone="0973000003", with_patient_profile=True
        )
        cls.admin = create_user(
            username="scribe_p_admin",
            role=User.UserRole.ADMIN,
            phone="0973000004",
            is_superuser=True,
        )
        cls.staff_admin = create_user(
            username="scribe_p_staff",
            role=User.UserRole.ADMIN,
            phone="0973000005",
        )
        User.objects.filter(pk=cls.staff_admin.pk).update(is_staff=True)
        cls.staff_admin.refresh_from_db()

    def setUp(self):
        self.pending_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
        )
        self.scheduled_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        self.completed_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.COMPLETED,
        )
        self.canceled_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.CANCELED,
        )
        self.other_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_b,
            status=Appointment.AppointmentStatus.PENDING,
        )

    def test_can_request_draft_only_assigned_doctor_on_active_pending_appointment(self):
        self.assertTrue(can_request_draft(self.doctor_a.user, self.pending_appt))

        for actor in (
            self.doctor_b.user,
            self.patient,
            self.admin,
            self.staff_admin,
            AnonymousUser(),
            None,
        ):
            self.assertFalse(can_request_draft(actor, self.pending_appt))

        for appt in (self.scheduled_appt, self.completed_appt, self.canceled_appt):
            self.assertFalse(can_request_draft(self.doctor_a.user, appt))

        self.pending_appt.active = False
        self.pending_appt.save(update_fields=["active"])
        self.assertFalse(can_request_draft(self.doctor_a.user, self.pending_appt))

    def test_view_and_mutate_draft_permissions_across_statuses_and_roles(self):
        ready_draft = _create_draft(
            self.pending_appt, self.doctor_a.user, 1, ConsultationDraft.Status.READY
        )
        dismissed_draft = _create_draft(
            self.pending_appt,
            self.doctor_a.user,
            2,
            ConsultationDraft.Status.DISMISSED,
        )

        self.assertTrue(can_view_draft(self.doctor_a.user, ready_draft))
        self.assertTrue(can_view_draft(self.doctor_a.user, dismissed_draft))
        self.assertTrue(can_apply_draft(self.doctor_a.user, ready_draft))
        self.assertTrue(can_dismiss_draft(self.doctor_a.user, ready_draft))
        self.assertFalse(can_apply_draft(self.doctor_a.user, dismissed_draft))
        self.assertFalse(can_dismiss_draft(self.doctor_a.user, dismissed_draft))

        self.assertFalse(
            can_view_draft(self.doctor_a.user, ready_draft, appointment=self.other_appt)
        )
        self.assertFalse(
            can_apply_draft(
                self.doctor_a.user, ready_draft, appointment=self.other_appt
            )
        )

        for actor in (
            self.doctor_b.user,
            self.patient,
            self.admin,
            self.staff_admin,
            AnonymousUser(),
        ):
            self.assertFalse(can_view_draft(actor, ready_draft))
            self.assertFalse(can_apply_draft(actor, ready_draft))
            self.assertFalse(can_dismiss_draft(actor, ready_draft))

    def test_inactive_or_superuser_doctor_and_reassignment_are_denied(self):
        ready_draft = _create_draft(
            self.pending_appt, self.doctor_a.user, 1, ConsultationDraft.Status.READY
        )
        req = DraftGenerationRequest.objects.create(
            appointment=self.pending_appt,
            requested_by=self.doctor_a.user,
            idempotency_key="perm-reassign",
        )

        for flag in ("is_active", "is_superuser"):
            original = getattr(self.doctor_a.user, flag)
            setattr(self.doctor_a.user, flag, flag == "is_superuser")
            self.assertFalse(can_request_draft(self.doctor_a.user, self.pending_appt))
            self.assertFalse(can_view_draft(self.doctor_a.user, ready_draft))
            self.assertFalse(can_view_request(self.doctor_a.user, req))
            self.assertFalse(can_apply_draft(self.doctor_a.user, ready_draft))
            setattr(self.doctor_a.user, flag, original)

        # Reassignment revokes old doctor and does not grant access to old doctor's draft/request.
        Appointment.objects.filter(pk=self.pending_appt.pk).update(doctor=self.doctor_b)
        self.pending_appt.refresh_from_db()
        ready_draft.refresh_from_db()
        req.refresh_from_db()
        self.assertFalse(can_request_draft(self.doctor_a.user, self.pending_appt))
        self.assertFalse(can_view_draft(self.doctor_a.user, ready_draft))
        self.assertFalse(can_view_request(self.doctor_a.user, req))
        self.assertFalse(can_view_draft(self.doctor_b.user, ready_draft))
        self.assertTrue(can_request_draft(self.doctor_b.user, self.pending_appt))

    def test_completed_appointment_only_allows_viewing_approved_draft_and_request(self):
        approved_draft = _create_draft(
            self.completed_appt,
            self.doctor_a.user,
            1,
            ConsultationDraft.Status.APPROVED,
        )
        ready_draft = _create_draft(
            self.completed_appt, self.doctor_a.user, 2, ConsultationDraft.Status.READY
        )
        dismissed_draft = _create_draft(
            self.completed_appt,
            self.doctor_a.user,
            3,
            ConsultationDraft.Status.DISMISSED,
        )

        self.assertTrue(can_view_draft(self.doctor_a.user, approved_draft))
        self.assertFalse(can_view_draft(self.doctor_a.user, ready_draft))
        self.assertFalse(can_view_draft(self.doctor_a.user, dismissed_draft))
        self.assertFalse(can_apply_draft(self.doctor_a.user, approved_draft))
        self.assertFalse(can_apply_draft(self.doctor_a.user, ready_draft))

        req_approved = DraftGenerationRequest.objects.create(
            appointment=self.completed_appt,
            requested_by=self.doctor_a.user,
            idempotency_key="comp-app",
            status=DraftGenerationRequest.Status.SUCCEEDED,
            result_draft=approved_draft,
            reused_existing_draft=True,
        )
        req_ready = DraftGenerationRequest.objects.create(
            appointment=self.completed_appt,
            requested_by=self.doctor_a.user,
            idempotency_key="comp-rdy",
            status=DraftGenerationRequest.Status.SUCCEEDED,
            result_draft=ready_draft,
            reused_existing_draft=True,
        )
        req_failed = DraftGenerationRequest.objects.create(
            appointment=self.completed_appt,
            requested_by=self.doctor_a.user,
            idempotency_key="comp-fail",
            status=DraftGenerationRequest.Status.FAILED,
            error_code="ERR",
        )
        self.assertTrue(can_view_request(self.doctor_a.user, req_approved))
        self.assertFalse(can_view_request(self.doctor_a.user, req_ready))
        self.assertFalse(can_view_request(self.doctor_a.user, req_failed))
        self.assertFalse(
            can_view_request(
                self.doctor_a.user, req_approved, appointment=self.other_appt
            )
        )

        for actor in (self.doctor_b.user, self.patient, self.admin):
            self.assertFalse(can_view_draft(actor, approved_draft))
            self.assertFalse(can_view_request(actor, req_approved))

    def test_drf_permission_wrappers_delegate_and_reject_unexpected_objects(self):
        draft = _create_draft(
            self.pending_appt, self.doctor_a.user, 1, ConsultationDraft.Status.READY
        )
        doc_req = SimpleNamespace(user=self.doctor_a.user)
        admin_req = SimpleNamespace(user=self.admin)
        spoof_obj = SimpleNamespace(appointment=self.pending_appt)

        self.assertTrue(
            CanRequestScribeDraft().has_object_permission(
                doc_req, None, self.pending_appt
            )
        )
        self.assertFalse(
            CanRequestScribeDraft().has_object_permission(doc_req, None, spoof_obj)
        )
        self.assertFalse(CanRequestScribeDraft().has_permission(admin_req, None))
        self.assertTrue(
            CanViewScribeObject().has_object_permission(doc_req, None, draft)
        )
        self.assertFalse(
            CanViewScribeObject().has_object_permission(
                doc_req, None, self.pending_appt
            )
        )
        self.assertTrue(
            CanMutateScribeDraft().has_object_permission(doc_req, None, draft)
        )
        self.assertFalse(
            CanMutateScribeDraft().has_object_permission(doc_req, None, spoof_obj)
        )
        self.assertFalse(
            CanMutateScribeDraft().has_object_permission(admin_req, None, draft)
        )
