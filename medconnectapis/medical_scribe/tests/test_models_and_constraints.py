from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from medconnectapp.models import Appointment, Specialty
from medconnectapp.tests.helpers import (
    create_appointment,
    create_doctor,
    create_user,
    ensure_default_lookup_rows,
)
from medical_scribe.exceptions import (
    ScribeImmutabilityError,
    ScribeScopeError,
    ScribeStateTransitionError,
    ScribeValidationError,
)
from medical_scribe.models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
    booking_reason_external_id,
    validate_draft_transition,
    validate_request_transition,
    validate_source_status_transition,
)


def _transition_draft(
    draft: ConsultationDraft, status: str, **fields
) -> ConsultationDraft:
    draft.status = status
    for name, value in fields.items():
        setattr(draft, name, value)
    draft.save()
    return draft


class ScribeModelsAndConstraintsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor_a = create_doctor(
            username="scribe_m_doc_a", specialty=cls.specialty, phone="0970000001"
        )
        cls.doctor_b = create_doctor(
            username="scribe_m_doc_b", specialty=cls.specialty, phone="0970000002"
        )
        cls.patient_a = create_user(
            username="scribe_m_pat_a", phone="0970000003", with_patient_profile=True
        )
        cls.patient_b = create_user(
            username="scribe_m_pat_b", phone="0970000004", with_patient_profile=True
        )

    def setUp(self):
        self.appt_a = create_appointment(
            patient=self.patient_a,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Đau đầu 4 ngày",
        )
        self.appt_b = create_appointment(
            patient=self.patient_b,
            doctor=self.doctor_b,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Ho khan",
        )

    def test_single_live_request_per_appointment_and_multiple_terminal(self):
        req_1 = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="key-1",
            status=DraftGenerationRequest.Status.QUEUED,
        )
        self.assertTrue(req_1.active_slot)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DraftGenerationRequest.objects.create(
                    appointment=self.appt_a,
                    requested_by=self.doctor_a.user,
                    idempotency_key="key-2",
                    status=DraftGenerationRequest.Status.PROCESSING,
                )

        req_other = DraftGenerationRequest.objects.create(
            appointment=self.appt_b,
            requested_by=self.doctor_b.user,
            idempotency_key="key-1",
            status=DraftGenerationRequest.Status.QUEUED,
        )
        self.assertTrue(req_other.active_slot)

        # Partial update_fields=["status"] to FAILED also clears active_slot in DB.
        req_1.status = DraftGenerationRequest.Status.FAILED
        req_1.save(update_fields=["status"])
        req_1.refresh_from_db()
        self.assertIsNone(req_1.active_slot)

        req_2 = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="key-2",
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        req_2.status = DraftGenerationRequest.Status.FAILED
        req_2.save(update_fields=["status"])
        req_2.refresh_from_db()
        self.assertIsNone(req_2.active_slot)

        req_3 = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="key-3",
            status=DraftGenerationRequest.Status.QUEUED,
        )
        self.assertTrue(req_3.active_slot)
        self.assertEqual(
            DraftGenerationRequest.objects.filter(appointment=self.appt_a).count(), 3
        )

    def test_db_checks_reject_invalid_rows_via_bulk_create(self):
        draft = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=1,
        )
        invalid_batches = [
            (
                DraftGenerationRequest,
                [
                    DraftGenerationRequest(
                        appointment=self.appt_a,
                        requested_by=self.doctor_a.user,
                        idempotency_key="bulk-null-slot",
                        status=DraftGenerationRequest.Status.QUEUED,
                        active_slot=None,
                    )
                ],
            ),
            (
                DraftGenerationRequest,
                [
                    DraftGenerationRequest(
                        appointment=self.appt_a,
                        requested_by=self.doctor_a.user,
                        idempotency_key="",
                        status=DraftGenerationRequest.Status.QUEUED,
                        active_slot=True,
                    )
                ],
            ),
            (
                DraftGenerationRequest,
                [
                    DraftGenerationRequest(
                        appointment=self.appt_a,
                        requested_by=self.doctor_a.user,
                        idempotency_key="bulk-no-result",
                        status=DraftGenerationRequest.Status.SUCCEEDED,
                        active_slot=None,
                    )
                ],
            ),
            (
                DraftGenerationRequest,
                [
                    DraftGenerationRequest(
                        appointment=self.appt_a,
                        requested_by=self.doctor_a.user,
                        idempotency_key="bulk-force-reuse",
                        force_regenerate=True,
                        status=DraftGenerationRequest.Status.SUCCEEDED,
                        active_slot=None,
                        result_draft=draft,
                        reused_existing_draft=True,
                    )
                ],
            ),
            (
                ConsultationDraft,
                [
                    ConsultationDraft(
                        appointment=self.appt_a,
                        created_by=self.doctor_a.user,
                        version_number=2,
                        status="QUEUED",
                    )
                ],
            ),
            (
                DraftSourceSnapshot,
                [
                    DraftSourceSnapshot(
                        draft=draft,
                        source_ref="m1",
                        source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
                        external_source_id="msg-bad-redact",
                        speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
                        content_snapshot="still here",
                        source_status=DraftSourceSnapshot.SourceStatus.CURRENT,
                        content_redacted=True,
                    )
                ],
            ),
        ]
        for model_cls, rows in invalid_batches:
            with self.assertRaises(IntegrityError):
                with transaction.atomic():
                    model_cls.objects.bulk_create(rows)

    def test_idempotency_key_unique_per_appointment(self):
        DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="same-key",
            status=DraftGenerationRequest.Status.FAILED,
            error_code="ERR",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DraftGenerationRequest.objects.create(
                    appointment=self.appt_a,
                    requested_by=self.doctor_a.user,
                    idempotency_key="same-key",
                    status=DraftGenerationRequest.Status.QUEUED,
                )

    def test_draft_creation_rules_and_version_uniqueness(self):
        draft = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=1,
        )
        self.assertEqual(draft.status, ConsultationDraft.Status.READY)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ConsultationDraft.objects.create(
                    appointment=self.appt_a,
                    created_by=self.doctor_a.user,
                    version_number=1,
                )
        v1_other = ConsultationDraft.objects.create(
            appointment=self.appt_b,
            created_by=self.doctor_b.user,
            version_number=1,
        )
        self.assertEqual(v1_other.version_number, 1)

        for bad_version in (None, 0):
            with self.assertRaises(ScribeValidationError):
                ConsultationDraft.objects.create(
                    appointment=self.appt_a,
                    created_by=self.doctor_a.user,
                    version_number=bad_version,
                )

        # ADR-0005: ConsultationDraft must start in READY.
        for bad_status in (
            ConsultationDraft.Status.APPROVED,
            ConsultationDraft.Status.DISMISSED,
        ):
            with self.assertRaises(ScribeValidationError):
                ConsultationDraft.objects.create(
                    appointment=self.appt_a,
                    created_by=self.doctor_a.user,
                    version_number=2,
                    status=bad_status,
                )

        # Failed request cannot produce a new ConsultationDraft.
        failed_req = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="failed-origin",
            status=DraftGenerationRequest.Status.FAILED,
            error_code="ERR",
        )
        with self.assertRaises(ScribeValidationError):
            ConsultationDraft.objects.create(
                appointment=self.appt_a,
                created_by=self.doctor_a.user,
                origin_request=failed_req,
                version_number=2,
            )

    def test_duplicate_sources_prevented_within_draft_but_allowed_across_versions(self):
        draft_v1 = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=1,
        )
        draft_v2 = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=2,
        )

        DraftSourceSnapshot.objects.create(
            draft=draft_v1,
            source_ref="r1",
            source_type=DraftSourceSnapshot.SourceType.BOOKING_REASON,
            external_source_id=booking_reason_external_id(self.appt_a.pk),
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="Đau đầu 4 ngày",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DraftSourceSnapshot.objects.create(
                    draft=draft_v1,
                    source_ref="r2",
                    source_type=DraftSourceSnapshot.SourceType.BOOKING_REASON,
                    external_source_id=booking_reason_external_id(self.appt_a.pk),
                    speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
                    content_snapshot="Đau đầu 4 ngày",
                )

        DraftSourceSnapshot.objects.create(
            draft=draft_v1,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="stream-msg-001",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="Em đau đầu 4 ngày rồi",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DraftSourceSnapshot.objects.create(
                    draft=draft_v1,
                    source_ref="m1",
                    source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
                    external_source_id="stream-msg-002",
                    speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
                    content_snapshot="Không sốt",
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DraftSourceSnapshot.objects.create(
                    draft=draft_v1,
                    source_ref="m2",
                    source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
                    external_source_id="stream-msg-001",
                    speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
                    content_snapshot="Em đau đầu 4 ngày rồi",
                )

        snap_v2 = DraftSourceSnapshot.objects.create(
            draft=draft_v2,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="stream-msg-001",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="Em đau đầu 4 ngày rồi",
        )
        self.assertEqual(snap_v2.draft_id, draft_v2.pk)

    def test_scope_guards_and_reassignment_reject_wrong_doctor_or_appointment(self):
        with self.assertRaises(ScribeScopeError):
            DraftGenerationRequest.objects.create(
                appointment=self.appt_a,
                requested_by=self.doctor_b.user,
                idempotency_key="bad-doc-req",
            )
        with self.assertRaises(ScribeScopeError):
            ConsultationDraft.objects.create(
                appointment=self.appt_a,
                created_by=self.doctor_b.user,
                version_number=1,
            )

        req_b = DraftGenerationRequest.objects.create(
            appointment=self.appt_b,
            requested_by=self.doctor_b.user,
            idempotency_key="req-b",
        )
        draft_b = ConsultationDraft.objects.create(
            appointment=self.appt_b,
            created_by=self.doctor_b.user,
            origin_request=req_b,
            version_number=1,
        )
        with self.assertRaises(ScribeScopeError):
            ConsultationDraft.objects.create(
                appointment=self.appt_a,
                created_by=self.doctor_a.user,
                origin_request=req_b,
                version_number=1,
            )

        req_a = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="req-a",
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        req_a.status = DraftGenerationRequest.Status.SUCCEEDED
        req_a.result_draft = draft_b
        req_a.reused_existing_draft = True
        with self.assertRaises(ScribeScopeError):
            req_a.save()

        # After reassignment, previous doctor is rejected and new doctor is allowed.
        Appointment.objects.filter(pk=self.appt_a.pk).update(doctor=self.doctor_b)
        self.appt_a.refresh_from_db()
        with self.assertRaises(ScribeScopeError):
            DraftGenerationRequest.objects.create(
                appointment=self.appt_a,
                requested_by=self.doctor_a.user,
                idempotency_key="after-reassign-a",
            )
        with self.assertRaises(ScribeScopeError):
            ConsultationDraft.objects.create(
                appointment=self.appt_a,
                created_by=self.doctor_a.user,
                version_number=1,
            )
        new_draft = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_b.user,
            version_number=1,
        )
        self.assertEqual(new_draft.created_by_id, self.doctor_b.user.id)

    def test_transition_rules_and_request_result_invariants(self):
        with self.assertRaises(ScribeStateTransitionError):
            validate_request_transition(
                DraftGenerationRequest.Status.PROCESSING,
                DraftGenerationRequest.Status.QUEUED,
            )
        with self.assertRaises(ScribeStateTransitionError):
            validate_request_transition(
                DraftGenerationRequest.Status.QUEUED,
                DraftGenerationRequest.Status.SUCCEEDED,
            )
        with self.assertRaises(ScribeStateTransitionError):
            validate_request_transition(
                DraftGenerationRequest.Status.SUCCEEDED,
                DraftGenerationRequest.Status.FAILED,
            )
        with self.assertRaises(ScribeStateTransitionError):
            validate_draft_transition(
                ConsultationDraft.Status.DISMISSED,
                ConsultationDraft.Status.APPROVED,
            )
        with self.assertRaises(ScribeStateTransitionError):
            validate_source_status_transition(
                DraftSourceSnapshot.SourceStatus.DELETED,
                DraftSourceSnapshot.SourceStatus.EDITED,
            )

        req = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="req-ok",
        )
        req.status = DraftGenerationRequest.Status.PROCESSING
        req.save(update_fields=["status"])

        draft = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            origin_request=req,
            version_number=1,
            input_hash="h_in_1",
            config_hash="h_cfg_1",
            structured_payload={"findings": [{"id": "f1", "symptom": "Đau đầu"}]},
        )

        req.status = DraftGenerationRequest.Status.SUCCEEDED
        req.result_draft = draft
        req.reused_existing_draft = True
        with self.assertRaises(ScribeValidationError):
            req.save()
        req.refresh_from_db()

        req.status = DraftGenerationRequest.Status.SUCCEEDED
        req.result_draft = draft
        req.reused_existing_draft = False
        req.completed_at = timezone.now()
        req.save()
        req.refresh_from_db()
        self.assertIsNone(req.active_slot)

        req.status = DraftGenerationRequest.Status.QUEUED
        req.result_draft = None
        with self.assertRaises(ScribeStateTransitionError):
            req.save()
        req.refresh_from_db()
        req.error_code = "TAMPERED"
        with self.assertRaises(ScribeImmutabilityError):
            req.save()

        req_force = DraftGenerationRequest.objects.create(
            appointment=self.appt_a,
            requested_by=self.doctor_a.user,
            idempotency_key="req-force",
            force_regenerate=True,
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        req_force.status = DraftGenerationRequest.Status.SUCCEEDED
        req_force.result_draft = draft
        for reuse_flag in (True, False):
            req_force.reused_existing_draft = reuse_flag
            with self.assertRaises(ScribeValidationError):
                req_force.save()

    def test_original_approved_and_dismissed_draft_content_are_immutable(self):
        draft = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=1,
            input_hash="h_in",
            config_hash="h_cfg",
            model_name="gemini-2.5-flash",
            prompt_version="p-v1",
            schema_version="s-v1",
            verifier_mode="A",
            input_tokens=100,
            output_tokens=40,
            latency_ms=500,
            validation_drop_counts={"invalid_source": 1},
            structured_payload={"findings": [{"id": "f1", "symptom": "Đau đầu"}]},
        )

        for field, bad_value in (
            ("structured_payload", {"findings": []}),
            ("input_hash", "tampered"),
            ("config_hash", "tampered"),
            ("model_name", "other-model"),
            ("prompt_version", "p-v2"),
            ("schema_version", "s-v2"),
            ("verifier_mode", "C"),
            ("input_tokens", 999),
            ("output_tokens", 999),
            ("latency_ms", 999),
            ("validation_drop_counts", {}),
        ):
            setattr(draft, field, bad_value)
            with self.assertRaises(ScribeImmutabilityError):
                draft.save()
            draft.refresh_from_db()

        _transition_draft(
            draft,
            ConsultationDraft.Status.APPROVED,
            selected_item_ids=["f1"],
            deselected_item_ids=[],
            saved_symptoms_snapshot="Triệu chứng:\n- Đau đầu",
            approved_at=timezone.now(),
        )
        for field, bad_value in (
            ("selected_item_ids", []),
            ("deselected_item_ids", ["f1"]),
            ("saved_symptoms_snapshot", "Tampered"),
            ("approved_at", timezone.now() + timedelta(minutes=1)),
        ):
            setattr(draft, field, bad_value)
            with self.assertRaises(ScribeImmutabilityError):
                draft.save()
            draft.refresh_from_db()

        draft.status = ConsultationDraft.Status.DISMISSED
        with self.assertRaises(ScribeStateTransitionError):
            draft.save()

        dismissed = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=2,
        )
        _transition_draft(
            dismissed,
            ConsultationDraft.Status.DISMISSED,
            dismissed_at=timezone.now(),
        )
        dismissed.status = ConsultationDraft.Status.APPROVED
        with self.assertRaises(ScribeStateTransitionError):
            dismissed.save()
        dismissed.refresh_from_db()
        dismissed.saved_symptoms_snapshot = "Should fail"
        with self.assertRaises(ScribeImmutabilityError):
            dismissed.save()

    def test_source_snapshot_deleted_redaction_and_approved_preservation(self):
        now = timezone.now()
        unapproved = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=1,
        )

        # Creating unapproved DELETED without clearing text + redacting fails.
        with self.assertRaises(ScribeValidationError):
            DraftSourceSnapshot.objects.create(
                draft=unapproved,
                source_ref="m_bad",
                source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
                external_source_id="msg-bad-create",
                speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
                source_status=DraftSourceSnapshot.SourceStatus.DELETED,
                content_snapshot="still present",
                content_redacted=False,
            )

        snap = DraftSourceSnapshot.objects.create(
            draft=unapproved,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-imm-snap",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=now,
            source_version="v1",
            content_snapshot="Original extracted text",
        )

        for field, bad_value in (
            ("speaker_role", DraftSourceSnapshot.SpeakerRole.DOCTOR),
            ("source_timestamp", now + timedelta(minutes=5)),
            ("source_version", "v2"),
            ("content_snapshot", "Rewritten text"),
            ("content_snapshot", ""),
        ):
            setattr(snap, field, bad_value)
            with self.assertRaises(ScribeImmutabilityError):
                snap.save()
            snap.refresh_from_db()

        # Marking DELETED without clearing text and setting redacted fails.
        snap.source_status = DraftSourceSnapshot.SourceStatus.DELETED
        with self.assertRaises(ScribeValidationError):
            snap.save()
        snap.refresh_from_db()

        # Partial update_fields=["source_status"] still clears text & redacts in DB.
        snap.source_status = DraftSourceSnapshot.SourceStatus.DELETED
        snap.content_snapshot = ""
        snap.content_redacted = True
        snap.save(update_fields=["source_status"])
        snap.refresh_from_db()
        self.assertEqual(snap.source_status, DraftSourceSnapshot.SourceStatus.DELETED)
        self.assertEqual(snap.content_snapshot, "")
        self.assertTrue(snap.content_redacted)

        snap.source_status = DraftSourceSnapshot.SourceStatus.EDITED
        snap.content_redacted = False
        with self.assertRaises(ScribeStateTransitionError):
            snap.save()
        snap.refresh_from_db()

        snap.content_redacted = False
        snap.content_snapshot = "Restored text"
        with self.assertRaises(ScribeImmutabilityError):
            snap.save()

        # Approved draft: reject redacted create, preserve content on DELETED,
        # and rely on saved parent status even if in-memory draft.status is tampered.
        approved = ConsultationDraft.objects.create(
            appointment=self.appt_a,
            created_by=self.doctor_a.user,
            version_number=2,
        )
        _transition_draft(
            approved,
            ConsultationDraft.Status.APPROVED,
            saved_symptoms_snapshot="Doctor final note",
        )
        with self.assertRaises(ScribeValidationError):
            DraftSourceSnapshot.objects.create(
                draft=approved,
                source_ref="m_red",
                source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
                external_source_id="msg-approved-red",
                speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
                source_status=DraftSourceSnapshot.SourceStatus.DELETED,
                content_snapshot="",
                content_redacted=True,
            )

        approved_snap = DraftSourceSnapshot.objects.create(
            draft=approved,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-approved",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="Preserved clinical text",
        )
        approved_snap.draft.status = ConsultationDraft.Status.READY
        approved_snap.source_status = DraftSourceSnapshot.SourceStatus.DELETED
        approved_snap.content_snapshot = ""
        approved_snap.content_redacted = True
        with self.assertRaises(ScribeImmutabilityError):
            approved_snap.save()
        approved_snap.refresh_from_db()

        approved_snap.source_status = DraftSourceSnapshot.SourceStatus.DELETED
        approved_snap.save()
        approved_snap.refresh_from_db()
        self.assertEqual(approved_snap.content_snapshot, "Preserved clinical text")
        self.assertFalse(approved_snap.content_redacted)
