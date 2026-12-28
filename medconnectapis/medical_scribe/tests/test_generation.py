from datetime import timedelta
from unittest.mock import MagicMock, patch

from celery.exceptions import Retry, SoftTimeLimitExceeded
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase
from rest_framework.throttling import ScopedRateThrottle

from medconnectapp.models import Appointment, Specialty, User
from medconnectapp.tests.helpers import (
    DUMMY_CACHES,
    TEST_STORAGES,
    create_appointment,
    create_doctor,
    create_user,
    ensure_default_lookup_rows,
    requires_real_row_locking,
    run_concurrently,
)
from medical_scribe import services
from medical_scribe.exceptions import ScribeScopeError
from medical_scribe.models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
    booking_reason_external_id,
)
from medical_scribe.tasks import generate_draft_task

LOCMEM_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "scribe-test-cache",
    }
}


class FakeStreamReadError(Exception):
    def __init__(self, message: str = "stream error", *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class FakeScribeAIError(Exception):
    def __init__(
        self,
        message: str = "ai error",
        *,
        code: str = "AI_ERROR",
        retryable: bool = False,
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _sample_messages():
    return [
        {
            "id": "msg-1",
            "text": "Em đau đầu 4 ngày rồi",
            "role": "PATIENT",
            "sender_id": "10",
            "created_at": "2026-12-28T01:00:00+00:00",
            "updated_at": "2026-12-28T01:00:00+00:00",
        },
        {
            "id": "msg-2",
            "text": "Có sốt không?",
            "role": "DOCTOR",
            "sender_id": "1",
            "created_at": "2026-12-28T01:01:00+00:00",
            "updated_at": "2026-12-28T01:01:00+00:00",
        },
    ]


def _sample_normalized():
    return [
        {
            "ref": "r1",
            "id": "r1",
            "text": "Đau đầu kéo dài",
            "role": "PATIENT",
            "sender_id": "10",
            "created_at": "2026-12-27T10:00:00+00:00",
            "updated_at": "2026-12-27T10:00:00+00:00",
        },
        {
            "ref": "m1",
            "id": "msg-1",
            "text": "Em đau đầu 4 ngày rồi",
            "role": "PATIENT",
            "sender_id": "10",
            "created_at": "2026-12-28T01:00:00+00:00",
            "updated_at": "2026-12-28T01:00:00+00:00",
        },
        {
            "ref": "m2",
            "id": "msg-2",
            "text": "Có sốt không?",
            "role": "DOCTOR",
            "sender_id": "1",
            "created_at": "2026-12-28T01:01:00+00:00",
            "updated_at": "2026-12-28T01:01:00+00:00",
        },
    ]


def _sample_ai_result(cited_refs=None):
    refs = cited_refs if cited_refs is not None else ["m1", "r1"]
    findings = []
    unconfirmed = []
    if "m1" in refs:
        findings.append(
            {
                "id": "f1",
                "symptom": "Đau đầu",
                "duration": "4 ngày",
                "status": "reported",
                "sources": ["m1"],
            }
        )
    if "r1" in refs:
        unconfirmed.append(
            {
                "id": "u1",
                "category": "findings",
                "symptom": "Đau đầu kéo dài",
                "sources": ["r1"],
            }
        )
    return {
        "structured_payload": {
            "findings": findings,
            "medication_history": [],
            "relevant_history": [],
            "allergies": [],
            "reported_vitals": [],
            "unconfirmed_booking_details": unconfirmed,
            "unanswered_questions": [],
            "conflicts": [],
        },
        "validation_drop_counts": {"missing_sources": 0},
        "input_tokens": 120,
        "output_tokens": 80,
        "latency_ms": 450,
        "model_name": "gemini-2.5-flash",
        "prompt_version": "p-v1",
        "schema_version": "s-v1",
    }


def _patch_deps(
    *,
    messages=None,
    normalized=None,
    hashes_value=("hash-in-1", "hash-cfg-1"),
    extract_result=None,
):
    stream_mock = MagicMock()
    stream_mock.StreamReadError = FakeStreamReadError
    stream_mock.read_messages.return_value = (
        _sample_messages() if messages is None else messages
    )

    ai_mock = MagicMock()
    ai_mock.ScribeAIError = FakeScribeAIError
    ai_mock.normalize.return_value = (
        _sample_normalized() if normalized is None else normalized
    )
    ai_mock.hashes.return_value = hashes_value
    ai_mock.extract.return_value = (
        _sample_ai_result() if extract_result is None else extract_result
    )
    return stream_mock, ai_mock


@override_settings(
    CACHES=DUMMY_CACHES,
    STORAGES=TEST_STORAGES,
    GEMINI_API_KEY="test-gemini-key",
    SCRIBE_MODEL="gemini-2.5-flash",
    SCRIBE_AI_TIMEOUT_MS=15000,
    SCRIBE_REQUEST_TIMEOUT_SECONDS=120,
    SCRIBE_MAX_RETRIES=2,
)
class ScribeGenerationRequestAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor_a = create_doctor(
            username="scribe_g_doc_a", specialty=cls.specialty, phone="0975000001"
        )
        cls.doctor_b = create_doctor(
            username="scribe_g_doc_b", specialty=cls.specialty, phone="0975000002"
        )
        cls.patient = create_user(
            username="scribe_g_pat", phone="0975000003", with_patient_profile=True
        )
        cls.admin = create_user(
            username="scribe_g_admin",
            role=User.UserRole.ADMIN,
            phone="0975000004",
            is_superuser=True,
        )
        cls.staff = create_user(
            username="scribe_g_staff",
            role=User.UserRole.ADMIN,
            phone="0975000005",
        )
        User.objects.filter(pk=cls.staff.pk).update(is_staff=True)
        cls.staff.refresh_from_db()

    def setUp(self):
        self.client = APIClient()
        self.appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Đau đầu kéo dài",
        )
        self.other_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_b,
            status=Appointment.AppointmentStatus.PENDING,
        )

    def _create_url(self, appt_id: int) -> str:
        return f"/appointments/{appt_id}/note-drafts/"

    def _detail_url(self, appt_id: int, req_id: int) -> str:
        return f"/appointments/{appt_id}/note-draft-requests/{req_id}/"

    def _dismiss_url(self, appt_id: int, draft_id: int) -> str:
        return f"/appointments/{appt_id}/note-drafts/{draft_id}/dismiss/"

    def test_post_creates_queued_request_and_dispatches_after_commit(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        with patch("medical_scribe.tasks.generate_draft_task.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                res = self.client.post(
                    self._create_url(self.appt.id),
                    {"force_regenerate": True},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="idem-1",
                )
            self.assertEqual(res.status_code, 202)
            self.assertEqual(len(callbacks), 1)
            req_id = res.data["request_id"]
            self.assertEqual(res.data["status"], "QUEUED")
            self.assertEqual(res.data["error_code"], "")
            mock_delay.assert_called_once_with(req_id)

        gen_req = DraftGenerationRequest.objects.get(pk=req_id)
        self.assertTrue(gen_req.force_regenerate)
        self.assertTrue(gen_req.active_slot)

    def test_post_validation_errors(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        res_missing = self.client.post(
            self._create_url(self.appt.id), {}, format="json"
        )
        self.assertEqual(res_missing.status_code, 400)

        res_blank = self.client.post(
            self._create_url(self.appt.id),
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="   ",
        )
        self.assertEqual(res_blank.status_code, 400)

        res_long = self.client.post(
            self._create_url(self.appt.id),
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="x" * 129,
        )
        self.assertEqual(res_long.status_code, 400)

        res_bad_bool = self.client.post(
            self._create_url(self.appt.id),
            {"force_regenerate": "not-a-bool"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="idem-bool",
        )
        self.assertEqual(res_bad_bool.status_code, 400)

    def test_idempotent_replay_and_join_active_request(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        with patch("medical_scribe.tasks.generate_draft_task.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                first = self.client.post(
                    self._create_url(self.appt.id),
                    {"force_regenerate": False},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="key-1",
                )
            with self.captureOnCommitCallbacks(execute=True):
                replay = self.client.post(
                    self._create_url(self.appt.id),
                    {"force_regenerate": False},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="key-1",
                )
            with self.captureOnCommitCallbacks(execute=True):
                joined = self.client.post(
                    self._create_url(self.appt.id),
                    {"force_regenerate": True},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="key-2",
                )

        self.assertEqual(first.status_code, 202)
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(joined.status_code, 202)
        self.assertEqual(first.data["request_id"], replay.data["request_id"])
        self.assertEqual(first.data["request_id"], joined.data["request_id"])
        self.assertEqual(DraftGenerationRequest.objects.count(), 1)
        mock_delay.assert_called_once()

        # Terminal replay returns 200 without creating a new request or task.
        req = DraftGenerationRequest.objects.get(pk=first.data["request_id"])
        req.status = DraftGenerationRequest.Status.FAILED
        req.error_code = "PROVIDER_ERROR"
        req.completed_at = timezone.now()
        req.save()

        with patch("medical_scribe.tasks.generate_draft_task.delay") as mock_delay_2:
            with self.captureOnCommitCallbacks(execute=True):
                done_replay = self.client.post(
                    self._create_url(self.appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="key-1",
                )
        self.assertEqual(done_replay.status_code, 200)
        self.assertEqual(done_replay.data["request_id"], req.id)
        self.assertEqual(done_replay.data["status"], "FAILED")
        self.assertEqual(done_replay.data["error_code"], "PROVIDER_ERROR")
        mock_delay_2.assert_not_called()

    def test_reassignment_blocks_joining_or_replaying_previous_doctors_request(self):
        DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="old-key",
            status=DraftGenerationRequest.Status.QUEUED,
        )
        Appointment.objects.filter(pk=self.appt.pk).update(doctor=self.doctor_b)

        self.client.force_authenticate(user=self.doctor_b.user)
        res_same_key = self.client.post(
            self._create_url(self.appt.id),
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="old-key",
        )
        self.assertEqual(res_same_key.status_code, 403)

        res_new_key = self.client.post(
            self._create_url(self.appt.id),
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="new-key",
        )
        self.assertEqual(res_new_key.status_code, 409)

    def test_permissions_and_cross_appointment_scope_denied(self):
        gen_req = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="scope-key",
        )
        draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor_a.user,
            version_number=1,
        )

        # Unauthenticated
        self.assertEqual(
            self.client.post(
                self._create_url(self.appt.id), {}, HTTP_IDEMPOTENCY_KEY="k"
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(self._detail_url(self.appt.id, gen_req.id)).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(self._dismiss_url(self.appt.id, draft.id)).status_code,
            401,
        )

        for actor in (self.doctor_b.user, self.patient, self.admin, self.staff):
            self.client.force_authenticate(user=actor)
            self.assertEqual(
                self.client.post(
                    self._create_url(self.appt.id), {}, HTTP_IDEMPOTENCY_KEY="k"
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(self._detail_url(self.appt.id, gen_req.id)).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(self._dismiss_url(self.appt.id, draft.id)).status_code,
                403,
            )

        # Cross-appointment path mismatch returns 404 even for owning doctor.
        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.get(
                self._detail_url(self.other_appt.id, gen_req.id)
            ).status_code,
            404,
        )
        self.client.force_authenticate(user=self.doctor_b.user)
        self.assertEqual(
            self.client.get(
                self._detail_url(self.other_appt.id, gen_req.id)
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                self._dismiss_url(self.other_appt.id, draft.id)
            ).status_code,
            404,
        )

    def test_get_returns_draft_with_inspection_and_handles_stream_failure(self):
        gen_req = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="get-ok",
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        payload = _sample_ai_result()["structured_payload"]
        draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor_a.user,
            origin_request=gen_req,
            version_number=1,
            structured_payload=payload,
        )
        snap = DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-1",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="Em đau đầu 4 ngày rồi",
        )
        gen_req.status = DraftGenerationRequest.Status.SUCCEEDED
        gen_req.result_draft = draft
        gen_req.completed_at = timezone.now()
        gen_req.save()

        url = self._detail_url(self.appt.id, gen_req.id)
        self.client.force_authenticate(user=self.doctor_a.user)
        inspection = {
            "sources": [
                {"ref": "m1", "text": snap.content_snapshot, "status": "CURRENT"}
            ],
            "freshness": "NEW_MESSAGES",
            "new_messages": [{"text": "Thêm tin mới", "role": "PATIENT"}],
        }
        with patch(
            "medical_scribe.stream.inspect_sources", return_value=inspection
        ) as inspect:
            res = self.client.get(url)
        inspect.assert_called_once_with(draft, actor=self.doctor_a.user)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["request_id"], gen_req.id)
        self.assertEqual(res.data["status"], "SUCCEEDED")
        self.assertEqual(res.data["draft"]["id"], draft.id)
        self.assertEqual(res.data["draft"]["version_number"], 1)
        self.assertEqual(res.data["draft"]["freshness"], "NEW_MESSAGES")
        self.assertEqual(len(res.data["draft"]["new_messages"]), 1)
        self.assertEqual(res.data["draft"]["sources"][0]["ref"], "m1")

        with patch("medconnectapp.utils.get_chat_client", side_effect=ConnectionError):
            offline = self.client.get(url)
            self.assertEqual(offline.status_code, 200)
            self.assertEqual(offline.data["draft"]["freshness"], "UNVERIFIED")
            self.assertEqual(
                offline.data["draft"]["sources"][0]["text"], snap.content_snapshot
            )

            snap.source_status = DraftSourceSnapshot.SourceStatus.EDITED
            snap.save()
            changed = self.client.get(url)
            self.assertEqual(changed.data["draft"]["freshness"], "CHANGED")

    def test_get_denies_on_scope_error_or_revocation_and_masks_redacted_text(self):
        gen_req = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="get-priv",
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor_a.user,
            origin_request=gen_req,
            version_number=1,
            structured_payload=_sample_ai_result()["structured_payload"],
        )
        snap = DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-1",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="Sensitive text to redact",
        )
        gen_req.status = DraftGenerationRequest.Status.SUCCEEDED
        gen_req.result_draft = draft
        gen_req.completed_at = timezone.now()
        gen_req.save()

        self.client.force_authenticate(user=self.doctor_a.user)

        # ScribeScopeError from inspect_sources -> 403, no clinical data
        with patch(
            "medical_scribe.stream.inspect_sources",
            side_effect=ScribeScopeError("scope mismatch"),
        ):
            res_scope = self.client.get(self._detail_url(self.appt.id, gen_req.id))
        self.assertEqual(res_scope.status_code, 403)
        self.assertNotIn("draft", res_scope.data)

        # Stale unredacted text returned by inspect_sources is masked by fresh DB state.
        def _redact_during_inspect(d, *, actor):
            snap.source_status = DraftSourceSnapshot.SourceStatus.DELETED
            snap.content_snapshot = ""
            snap.content_redacted = True
            snap.save()
            return {
                "sources": [
                    {
                        "ref": "m1",
                        "text": "Sensitive text to redact",
                        "role": "PATIENT",
                        "created_at": "2026-12-28T01:00:00+00:00",
                        "status": "CURRENT",
                    }
                ],
                "freshness": "CHANGED",
                "new_messages": [],
            }

        with patch(
            "medical_scribe.stream.inspect_sources", side_effect=_redact_during_inspect
        ):
            res_redacted = self.client.get(self._detail_url(self.appt.id, gen_req.id))
        self.assertEqual(res_redacted.status_code, 200)
        self.assertEqual(res_redacted.data["draft"]["sources"][0]["text"], "")
        self.assertEqual(res_redacted.data["draft"]["sources"][0]["status"], "DELETED")

        # Revocation during inspect_sources -> 403, no clinical data
        def _revoke_during_inspect(d, *, actor):
            Appointment.objects.filter(pk=self.appt.pk).update(
                status=Appointment.AppointmentStatus.COMPLETED
            )
            return {"sources": [], "freshness": "CURRENT", "new_messages": []}

        with patch(
            "medical_scribe.stream.inspect_sources", side_effect=_revoke_during_inspect
        ):
            res_revoked = self.client.get(self._detail_url(self.appt.id, gen_req.id))
        self.assertEqual(res_revoked.status_code, 403)
        self.assertNotIn("draft", res_revoked.data)

    def test_completed_appointment_get_only_allows_approved_draft(self):
        ready_draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor_a.user,
            version_number=1,
        )
        approved_draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor_a.user,
            version_number=2,
        )
        approved_draft.status = ConsultationDraft.Status.APPROVED
        approved_draft.approved_at = timezone.now()
        approved_draft.save()

        req_ready = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="comp-ready",
            status=DraftGenerationRequest.Status.SUCCEEDED,
            result_draft=ready_draft,
            reused_existing_draft=True,
        )
        req_approved = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="comp-approved",
            status=DraftGenerationRequest.Status.SUCCEEDED,
            result_draft=approved_draft,
            reused_existing_draft=True,
        )
        Appointment.objects.filter(pk=self.appt.pk).update(
            status=Appointment.AppointmentStatus.COMPLETED
        )

        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.get(self._detail_url(self.appt.id, req_ready.id)).status_code,
            403,
        )
        with patch("medical_scribe.stream._fetch_raw_messages", return_value={}):
            res = self.client.get(self._detail_url(self.appt.id, req_approved.id))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["draft"]["status"], "APPROVED")

    def test_expired_live_request_recovers_on_get_and_post(self):
        stale = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="stale-1",
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        DraftGenerationRequest.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(seconds=125)
        )

        self.client.force_authenticate(user=self.doctor_a.user)
        res_get = self.client.get(self._detail_url(self.appt.id, stale.id))
        self.assertEqual(res_get.status_code, 200)
        self.assertEqual(res_get.data["status"], "FAILED")
        self.assertEqual(res_get.data["error_code"], "TIMEOUT")

        stale.refresh_from_db()
        self.assertIsNone(stale.active_slot)

        # POST now succeeds with a fresh request because active_slot was freed.
        with patch("medical_scribe.tasks.generate_draft_task.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                res_post = self.client.post(
                    self._create_url(self.appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="fresh-1",
                )
        self.assertEqual(res_post.status_code, 202)
        self.assertNotEqual(res_post.data["request_id"], stale.id)
        mock_delay.assert_called_once_with(res_post.data["request_id"])

    def test_post_expires_stale_active_request_automatically(self):
        stale = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key="stale-post",
            status=DraftGenerationRequest.Status.QUEUED,
        )
        DraftGenerationRequest.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(seconds=200)
        )

        self.client.force_authenticate(user=self.doctor_a.user)
        with patch("medical_scribe.tasks.generate_draft_task.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.post(
                    self._create_url(self.appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="fresh-after-stale",
                )
        self.assertEqual(res.status_code, 202)
        stale.refresh_from_db()
        self.assertEqual(stale.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(stale.error_code, "TIMEOUT")
        self.assertIsNone(stale.active_slot)
        mock_delay.assert_called_once_with(res.data["request_id"])

    def test_enqueue_failure_marks_request_failed(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        with patch(
            "medical_scribe.tasks.generate_draft_task.delay",
            side_effect=RuntimeError("broker down"),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.post(
                    self._create_url(self.appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="enqueue-fail",
                )
        self.assertEqual(res.status_code, 202)
        req = DraftGenerationRequest.objects.get(pk=res.data["request_id"])
        self.assertEqual(req.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req.error_code, "ENQUEUE_FAILED")
        self.assertIsNone(req.active_slot)

    def test_dismiss_draft_returns_204_and_blocks_repeat(self):
        draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor_a.user,
            version_number=1,
        )
        self.client.force_authenticate(user=self.doctor_a.user)
        res = self.client.post(self._dismiss_url(self.appt.id, draft.id))
        self.assertEqual(res.status_code, 204)

        draft.refresh_from_db()
        self.assertEqual(draft.status, ConsultationDraft.Status.DISMISSED)
        self.assertIsNotNone(draft.dismissed_at)

        # Dismissing again is denied.
        res_again = self.client.post(self._dismiss_url(self.appt.id, draft.id))
        self.assertEqual(res_again.status_code, 403)

    @override_settings(CACHES=LOCMEM_CACHES)
    def test_per_doctor_post_throttle_returns_429_with_retry_after(self):
        cache.clear()
        with patch.dict(
            ScopedRateThrottle.THROTTLE_RATES,
            {
                "scribe_generate": "1/m",
                "scribe_read": "60/m",
                "scribe_dismiss": "20/m",
            },
        ):
            self.client.force_authenticate(user=self.doctor_a.user)
            with patch("medical_scribe.tasks.generate_draft_task.delay"):
                res1 = self.client.post(
                    self._create_url(self.appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="thr-1",
                )
                res2 = self.client.post(
                    self._create_url(self.appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="thr-2",
                )
            self.assertEqual(res1.status_code, 202)
            self.assertEqual(res2.status_code, 429)
            self.assertIn("Retry-After", res2.headers)

            # Second doctor has a separate throttle bucket.
            self.client.force_authenticate(user=self.doctor_b.user)
            with patch("medical_scribe.tasks.generate_draft_task.delay"):
                res_other = self.client.post(
                    self._create_url(self.other_appt.id),
                    {},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="thr-other",
                )
            self.assertEqual(res_other.status_code, 202)


@override_settings(
    CACHES=DUMMY_CACHES,
    STORAGES=TEST_STORAGES,
    GEMINI_API_KEY="test-gemini-key",
    SCRIBE_MODEL="gemini-2.5-flash",
    SCRIBE_AI_TIMEOUT_MS=15000,
    SCRIBE_REQUEST_TIMEOUT_SECONDS=120,
    SCRIBE_MAX_RETRIES=2,
)
class ScribeGenerationWorkerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor_a = create_doctor(
            username="scribe_w_doc_a", specialty=cls.specialty, phone="0976000001"
        )
        cls.doctor_b = create_doctor(
            username="scribe_w_doc_b", specialty=cls.specialty, phone="0976000002"
        )
        cls.patient = create_user(
            username="scribe_w_pat", phone="0976000003", with_patient_profile=True
        )

    def setUp(self):
        self.appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Đau đầu kéo dài",
        )

    def _make_request(
        self,
        key: str = "worker-key-1",
        *,
        force: bool = False,
        status: str = DraftGenerationRequest.Status.QUEUED,
    ) -> DraftGenerationRequest:
        return DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor_a.user,
            idempotency_key=key,
            force_regenerate=force,
            status=status,
        )

    def test_worker_creates_draft_and_cited_only_snapshots(self):
        req = self._make_request()
        stream_mock, ai_mock = _patch_deps()

        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id)

        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.SUCCEEDED)
        self.assertIsNone(req.active_slot)
        self.assertFalse(req.reused_existing_draft)
        self.assertIsNotNone(req.completed_at)

        draft = req.result_draft
        self.assertEqual(draft.version_number, 1)
        self.assertEqual(draft.status, ConsultationDraft.Status.READY)
        self.assertEqual(draft.origin_request_id, req.id)
        self.assertEqual(draft.input_hash, "hash-in-1")
        self.assertEqual(draft.config_hash, "hash-cfg-1")
        self.assertEqual(draft.input_tokens, 120)
        self.assertEqual(draft.output_tokens, 80)
        self.assertEqual(draft.latency_ms, 450)
        self.assertEqual(draft.prompt_version, "p-v1")
        self.assertEqual(draft.schema_version, "s-v1")
        self.assertEqual(draft.verifier_mode, "A")

        # Only cited refs (m1 and r1) are snapshotted; uncited m2 is excluded.
        snaps = {s.source_ref: s for s in draft.source_snapshots.all()}
        self.assertEqual(set(snaps.keys()), {"m1", "r1"})
        self.assertEqual(
            snaps["r1"].source_type, DraftSourceSnapshot.SourceType.BOOKING_REASON
        )
        self.assertEqual(
            snaps["r1"].external_source_id, booking_reason_external_id(self.appt.id)
        )
        self.assertEqual(
            snaps["m1"].source_type, DraftSourceSnapshot.SourceType.CHAT_MESSAGE
        )
        self.assertEqual(snaps["m1"].external_source_id, "msg-1")

    def test_booking_timestamp_preserved_on_r1_before_hash_extract_and_snapshot(self):
        normalized = _sample_normalized()
        normalized[0] = {**normalized[0], "created_at": None, "updated_at": None}
        req = self._make_request("booking-ts")
        stream_mock, ai_mock = _patch_deps(normalized=normalized)

        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id)

        expected_iso = self.appt.created_at.isoformat()
        hashed_sources = ai_mock.hashes.call_args.args[0]
        extracted_sources = ai_mock.extract.call_args.args[0]
        hashed_r1 = next(s for s in hashed_sources if s["ref"] == "r1")
        extracted_r1 = next(s for s in extracted_sources if s["ref"] == "r1")
        self.assertEqual(hashed_r1["created_at"], expected_iso)
        self.assertEqual(extracted_r1["created_at"], expected_iso)

        req.refresh_from_db()
        r1_snap = req.result_draft.source_snapshots.get(source_ref="r1")
        self.assertEqual(r1_snap.source_timestamp, self.appt.created_at)
        self.assertEqual(r1_snap.source_version, expected_iso[:64])

    def test_duplicate_worker_delivery_is_ignored(self):
        req = self._make_request(status=DraftGenerationRequest.Status.PROCESSING)
        stream_mock, ai_mock = _patch_deps()

        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id, is_retry=False)

        stream_mock.read_messages.assert_not_called()
        ai_mock.extract.assert_not_called()
        self.assertEqual(ConsultationDraft.objects.count(), 0)

    def test_cache_hit_reuses_ready_draft_and_force_creates_new_version(self):
        req1 = self._make_request("cache-1")
        stream_mock, ai_mock = _patch_deps()

        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req1.id)
            draft_v1 = ConsultationDraft.objects.get(appointment=self.appt)

            req2 = self._make_request("cache-2", force=False)
            ai_mock.extract.reset_mock()
            services.execute_generation_request(req2.id)

            req2.refresh_from_db()
            self.assertEqual(req2.status, DraftGenerationRequest.Status.SUCCEEDED)
            self.assertTrue(req2.reused_existing_draft)
            self.assertEqual(req2.result_draft_id, draft_v1.id)
            ai_mock.extract.assert_not_called()
            self.assertEqual(ConsultationDraft.objects.count(), 1)

            # Force regenerate bypasses cache and creates version 2.
            req3 = self._make_request("cache-3", force=True)
            services.execute_generation_request(req3.id)

            req3.refresh_from_db()
            self.assertEqual(req3.status, DraftGenerationRequest.Status.SUCCEEDED)
            self.assertFalse(req3.reused_existing_draft)
            self.assertNotEqual(req3.result_draft_id, draft_v1.id)
            self.assertEqual(req3.result_draft.version_number, 2)
            ai_mock.extract.assert_called_once()

    def test_tainted_snapshot_draft_is_not_reused(self):
        req1 = self._make_request("taint-1")
        stream_mock, ai_mock = _patch_deps()
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req1.id)
            draft_v1 = ConsultationDraft.objects.get(appointment=self.appt)
            snap = DraftSourceSnapshot.objects.get(draft=draft_v1, source_ref="m1")
            snap.source_status = DraftSourceSnapshot.SourceStatus.EDITED
            snap.save()

            req2 = self._make_request("taint-2", force=False)
            ai_mock.extract.reset_mock()
            services.execute_generation_request(req2.id)

        req2.refresh_from_db()
        self.assertEqual(req2.status, DraftGenerationRequest.Status.SUCCEEDED)
        self.assertFalse(req2.reused_existing_draft)
        self.assertEqual(req2.result_draft.version_number, 2)
        ai_mock.extract.assert_called_once()

    def test_cache_invalidated_between_read_and_finalize_falls_back_to_ai(self):
        req1 = self._make_request("inv-1")
        stream_mock, ai_mock = _patch_deps()
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req1.id)
            draft_v1 = ConsultationDraft.objects.get(appointment=self.appt)

            req2 = self._make_request("inv-2", force=False)
            ai_mock.extract.reset_mock()
            real_find = services._find_reusable_draft

            def _find_then_dismiss(**kwargs):
                found = real_find(**kwargs)
                if found is not None:
                    found.status = ConsultationDraft.Status.DISMISSED
                    found.dismissed_at = timezone.now()
                    found.save(update_fields=["status", "dismissed_at", "updated_at"])
                return found

            with patch(
                "medical_scribe.services._find_reusable_draft",
                side_effect=_find_then_dismiss,
            ):
                services.execute_generation_request(req2.id)

        req2.refresh_from_db()
        self.assertEqual(req2.status, DraftGenerationRequest.Status.SUCCEEDED)
        self.assertFalse(req2.reused_existing_draft)
        self.assertNotEqual(req2.result_draft_id, draft_v1.id)
        self.assertEqual(req2.result_draft.version_number, 2)
        ai_mock.extract.assert_called_once()

    def test_stale_worker_after_timeout_does_not_write_draft(self):
        req = self._make_request("stale-worker")
        stream_mock, ai_mock = _patch_deps()

        def _timeout_during_ai(*args, **kwargs):
            DraftGenerationRequest.objects.filter(pk=req.pk).update(
                status=DraftGenerationRequest.Status.FAILED,
                active_slot=None,
                error_code="TIMEOUT",
                completed_at=timezone.now(),
            )
            return _sample_ai_result()

        ai_mock.extract.side_effect = _timeout_during_ai

        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id)

        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req.error_code, "TIMEOUT")
        self.assertEqual(ConsultationDraft.objects.count(), 0)
        self.assertEqual(DraftSourceSnapshot.objects.count(), 0)

    def test_deadline_expiry_prevents_ai_call(self):
        req = self._make_request("expired-claim")
        DraftGenerationRequest.objects.filter(pk=req.pk).update(
            created_at=timezone.now() - timedelta(seconds=130)
        )
        stream_mock, ai_mock = _patch_deps()
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id)

        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req.error_code, "TIMEOUT")
        stream_mock.read_messages.assert_not_called()
        ai_mock.extract.assert_not_called()

    def test_revocation_at_claim_and_before_write_blocks_draft(self):
        # Revocation before claim (reassigned)
        req1 = self._make_request("rev-claim")
        Appointment.objects.filter(pk=self.appt.pk).update(doctor=self.doctor_b)
        stream_mock, ai_mock = _patch_deps()
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req1.id)
        req1.refresh_from_db()
        self.assertEqual(req1.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req1.error_code, "PERMISSION_DENIED")
        ai_mock.extract.assert_not_called()

        # Restore assignment and revoke during AI call (appointment completed)
        Appointment.objects.filter(pk=self.appt.pk).update(
            doctor=self.doctor_a, status=Appointment.AppointmentStatus.PENDING
        )
        req2 = self._make_request("rev-write")

        def _complete_during_ai(*args, **kwargs):
            Appointment.objects.filter(pk=self.appt.pk).update(
                status=Appointment.AppointmentStatus.COMPLETED
            )
            return _sample_ai_result()

        ai_mock.extract.side_effect = _complete_during_ai
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req2.id)
        req2.refresh_from_db()
        self.assertEqual(req2.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req2.error_code, "PERMISSION_DENIED")
        self.assertEqual(ConsultationDraft.objects.count(), 0)

    def test_retryable_and_non_retryable_errors_and_task_retry(self):
        # Non-retryable Stream error
        req_stream_nr = self._make_request("err-stream-nr")
        stream_mock, ai_mock = _patch_deps()
        stream_mock.read_messages.side_effect = FakeStreamReadError(
            "secret chat fail", retryable=False
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_stream_nr.id)
        req_stream_nr.refresh_from_db()
        self.assertEqual(req_stream_nr.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_stream_nr.error_code, "STREAM_ERROR")
        self.assertEqual(req_stream_nr.error_detail, "")

        # Non-retryable AI error
        req_ai_nr = self._make_request("err-ai-nr")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.extract.side_effect = FakeScribeAIError(
            "bad key", code="INVALID_API_KEY", retryable=False
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_ai_nr.id)
        req_ai_nr.refresh_from_db()
        self.assertEqual(req_ai_nr.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_ai_nr.error_code, "INVALID_API_KEY")

        # Empty normalized sources
        req_empty = self._make_request("err-empty")
        stream_mock, ai_mock = _patch_deps(normalized=[])
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_empty.id)
        req_empty.refresh_from_db()
        self.assertEqual(req_empty.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_empty.error_code, "EMPTY_SOURCES")

        # Unknown cited ref
        req_badref = self._make_request("err-badref")
        bad_result = _sample_ai_result(cited_refs=["m1"])
        bad_result["structured_payload"]["findings"][0]["sources"] = ["m999"]
        stream_mock, ai_mock = _patch_deps(extract_result=bad_result)
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_badref.id)
        req_badref.refresh_from_db()
        self.assertEqual(req_badref.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_badref.error_code, "INVALID_SOURCE_REF")

        # Non-retryable AI error with unsafe code is sanitized.
        req_ai_unsafe = self._make_request("err-ai-unsafe")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.extract.side_effect = FakeScribeAIError(
            "raw provider body", code="unsafe secret text!", retryable=False
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_ai_unsafe.id)
        req_ai_unsafe.refresh_from_db()
        self.assertEqual(req_ai_unsafe.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_ai_unsafe.error_code, "AI_ERROR")

        # Lowercase Phase 2 AI error codes are normalized to uppercase.
        req_ai_lower = self._make_request("err-ai-lower")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.extract.side_effect = FakeScribeAIError(
            "all dropped", code="unreliable_output", retryable=False
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_ai_lower.id)
        req_ai_lower.refresh_from_db()
        self.assertEqual(req_ai_lower.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_ai_lower.error_code, "UNRELIABLE_OUTPUT")

        # normalize()/hashes() ScribeAIError fails cleanly without calling AI extract.
        req_norm_err = self._make_request("err-normalize")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.normalize.side_effect = FakeScribeAIError(
            "bad input", code="BAD_INPUT", retryable=False
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_norm_err.id)
        req_norm_err.refresh_from_db()
        self.assertEqual(req_norm_err.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_norm_err.error_code, "BAD_INPUT")
        ai_mock.extract.assert_not_called()

        req_hash_err = self._make_request("err-hashes")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.hashes.side_effect = FakeScribeAIError(
            "hash fail", code="HASH_ERROR", retryable=False
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_hash_err.id)
        req_hash_err.refresh_from_db()
        self.assertEqual(req_hash_err.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_hash_err.error_code, "HASH_ERROR")
        ai_mock.extract.assert_not_called()

        # All-items-rejected empty payload fails non-retryably with UNRELIABLE_OUTPUT.
        req_unreliable = self._make_request("err-unreliable")
        empty_payload_result = _sample_ai_result(cited_refs=[])
        stream_mock, ai_mock = _patch_deps(extract_result=empty_payload_result)
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_unreliable.id)
        req_unreliable.refresh_from_db()
        self.assertEqual(req_unreliable.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_unreliable.error_code, "UNRELIABLE_OUTPUT")
        self.assertEqual(ConsultationDraft.objects.count(), 0)

        # Missing API key
        req_nokey = self._make_request("err-nokey")
        stream_mock, ai_mock = _patch_deps()
        with (
            override_settings(GEMINI_API_KEY=""),
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req_nokey.id)
        req_nokey.refresh_from_db()
        self.assertEqual(req_nokey.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req_nokey.error_code, "CONFIG_ERROR")

    def test_retryable_error_has_no_raw_provider_cause_chain(self):
        req_retry_chain = self._make_request("err-retry-chain")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.extract.side_effect = FakeScribeAIError(
            "secret provider message", code="RATE_LIMITED", retryable=True
        )
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            with self.assertRaises(services.RetryableGenerationError) as ctx:
                services.execute_generation_request(req_retry_chain.id)
        self.assertEqual(ctx.exception.error_code, "RATE_LIMITED")
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)

    def test_celery_task_retries_then_fails_and_handles_soft_timeout(self):
        req = self._make_request("task-retry")
        stream_mock, ai_mock = _patch_deps()
        ai_mock.extract.side_effect = FakeScribeAIError(
            "rate limit", code="RATE_LIMITED", retryable=True
        )

        # First attempt triggers retry
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
            patch.object(
                generate_draft_task, "retry", side_effect=Retry("retry")
            ) as mock_retry,
        ):
            generate_draft_task.push_request(retries=0)
            try:
                with self.assertRaises(Retry):
                    generate_draft_task.run(req.id)
            finally:
                generate_draft_task.pop_request()
        mock_retry.assert_called_once()
        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.PROCESSING)

        # Exhausted retry marks FAILED
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            generate_draft_task.push_request(retries=2)
            try:
                generate_draft_task.run(req.id)
            finally:
                generate_draft_task.pop_request()
        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req.error_code, "RATE_LIMITED")

        # SoftTimeLimitExceeded marks TIMEOUT
        req2 = self._make_request("task-soft-timeout")
        with patch(
            "medical_scribe.tasks.execute_generation_request",
            side_effect=SoftTimeLimitExceeded(),
        ):
            generate_draft_task.run(req2.id)
        req2.refresh_from_db()
        self.assertEqual(req2.status, DraftGenerationRequest.Status.FAILED)
        self.assertEqual(req2.error_code, "TIMEOUT")

    def test_retry_succeeds_while_processing(self):
        req = self._make_request(
            "retry-ok", status=DraftGenerationRequest.Status.PROCESSING
        )
        stream_mock, ai_mock = _patch_deps()
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id, is_retry=True)
        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.SUCCEEDED)
        self.assertEqual(ConsultationDraft.objects.count(), 1)

    def test_logs_contain_no_sensitive_chat_or_key(self):
        req = self._make_request("log-safe")
        stream_mock, ai_mock = _patch_deps()
        with (
            self.assertLogs("medical_scribe", level="INFO") as captured,
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            services.execute_generation_request(req.id)
        joined_logs = "\n".join(captured.output)
        self.assertNotIn("Em đau đầu", joined_logs)
        self.assertNotIn("Đau đầu kéo dài", joined_logs)
        self.assertNotIn("test-gemini-key", joined_logs)
        self.assertNotIn("log-safe", joined_logs)


@requires_real_row_locking
@override_settings(
    CACHES=DUMMY_CACHES,
    STORAGES=TEST_STORAGES,
    GEMINI_API_KEY="test-gemini-key",
    SCRIBE_MODEL="gemini-2.5-flash",
    SCRIBE_AI_TIMEOUT_MS=15000,
    SCRIBE_REQUEST_TIMEOUT_SECONDS=120,
    SCRIBE_MAX_RETRIES=2,
)
class ScribeGenerationConcurrencyTests(TransactionTestCase):
    def setUp(self):
        ensure_default_lookup_rows()
        self.specialty = Specialty.objects.create(name="Nội tổng quát")
        self.doctor = create_doctor(
            username="scribe_c_doc", specialty=self.specialty, phone="0977000001"
        )
        self.patient = create_user(
            username="scribe_c_pat", phone="0977000002", with_patient_profile=True
        )
        self.appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Đau đầu",
        )

    def test_concurrent_post_requests_produce_single_live_request(self):
        with patch("medical_scribe.services._enqueue_generation_task") as mock_enqueue:
            outcomes = run_concurrently(
                [
                    lambda: services.create_or_get_generation_request(
                        self.doctor.user,
                        self.appt.id,
                        idempotency_key="conc-k1",
                        force_regenerate=False,
                    ),
                    lambda: services.create_or_get_generation_request(
                        self.doctor.user,
                        self.appt.id,
                        idempotency_key="conc-k2",
                        force_regenerate=True,
                    ),
                ]
            )
        failures = [val for ok, val in outcomes if not ok]
        self.assertEqual(failures, [])
        req_ids = {val[0].id for ok, val in outcomes if ok}
        self.assertEqual(len(req_ids), 1)
        self.assertEqual(DraftGenerationRequest.objects.count(), 1)
        mock_enqueue.assert_called_once()

    def test_concurrent_workers_create_single_draft(self):
        req = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor.user,
            idempotency_key="conc-worker",
            status=DraftGenerationRequest.Status.QUEUED,
        )
        stream_mock, ai_mock = _patch_deps()
        with (
            patch("medical_scribe.services.stream", stream_mock),
            patch("medical_scribe.services.ai", ai_mock),
        ):
            outcomes = run_concurrently(
                [
                    lambda: services.execute_generation_request(req.id),
                    lambda: services.execute_generation_request(req.id),
                ]
            )
        failures = [val for ok, val in outcomes if not ok]
        self.assertEqual(failures, [])
        req.refresh_from_db()
        self.assertEqual(req.status, DraftGenerationRequest.Status.SUCCEEDED)
        self.assertEqual(ConsultationDraft.objects.count(), 1)
        self.assertEqual(ai_mock.extract.call_count, 1)
