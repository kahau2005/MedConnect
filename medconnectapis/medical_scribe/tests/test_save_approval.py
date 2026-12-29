from datetime import datetime
from datetime import timezone as dt_timezone
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APITestCase

from medconnectapp.models import Appointment, Disease, Specialty
from medconnectapp.services import appointments as appointment_service
from medconnectapp.services.exceptions import ConflictError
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
from medical_scribe import stream
from medical_scribe.models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
    booking_reason_external_id,
)
from medical_scribe.tests.test_stream import _fake_msg, _utc


def _sample_payload() -> dict:
    return {
        "findings": [
            {
                "id": "findings:a1",
                "symptom": "Đau đầu",
                "status": "reported",
                "sources": ["m1"],
            },
            {
                "id": "findings:b2",
                "symptom": "Sốt",
                "status": "denied",
                "sources": ["m2"],
            },
        ],
        "medication_history": [],
        "relevant_history": [],
        "allergies": [],
        "reported_vitals": [],
        "unconfirmed_booking_details": [
            {
                "id": "unconfirmed_booking_details:c3",
                "category": "findings",
                "text": "Chóng mặt",
                "sources": ["r1"],
            }
        ],
        "unanswered_questions": [
            {
                "id": "unanswered_questions:q9",
                "text": "Chưa trả lời buồn nôn",
                "sources": ["m2"],
            }
        ],
        "conflicts": [],
    }


def _make_draft(
    appointment: Appointment,
    doctor_user,
    *,
    version: int = 1,
    status: str = ConsultationDraft.Status.READY,
) -> tuple[ConsultationDraft, dict[str, DraftSourceSnapshot]]:
    req = DraftGenerationRequest.objects.create(
        appointment=appointment,
        requested_by=doctor_user,
        idempotency_key=f"p5-v{version}-{appointment.id}",
    )
    DraftGenerationRequest.objects.filter(pk=req.pk).update(created_at=_utc(5))
    req.refresh_from_db()

    draft = ConsultationDraft.objects.create(
        appointment=appointment,
        created_by=doctor_user,
        origin_request=req,
        version_number=version,
        structured_payload=_sample_payload(),
    )
    req.status = DraftGenerationRequest.Status.PROCESSING
    req.save(update_fields=["status"])
    req.status = DraftGenerationRequest.Status.SUCCEEDED
    req.result_draft = draft
    req.completed_at = timezone.now()
    req.save(update_fields=["status", "result_draft", "completed_at"])

    snaps = {
        "r1": DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="r1",
            source_type=DraftSourceSnapshot.SourceType.BOOKING_REASON,
            external_source_id=booking_reason_external_id(appointment.id),
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=appointment.created_at,
            content_snapshot=appointment.reason or "",
        ),
        "m1": DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-1",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(1),
            source_version=_utc(1).isoformat(),
            content_snapshot="Em đau đầu 4 ngày rồi",
        ),
        "m2": DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m2",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-2",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Em không sốt",
        ),
    }
    if status != ConsultationDraft.Status.READY:
        draft.status = status
        if status == ConsultationDraft.Status.APPROVED:
            draft.approved_at = timezone.now()
        else:
            draft.dismissed_at = timezone.now()
        draft.save()
    return draft, snaps


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class Phase5SaveAndApprovalAPITests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.disease_1, _ = ensure_default_lookup_rows()
        cls.disease_2 = Disease.objects.create(name="Đau nửa đầu")
        cls.specialty = Specialty.objects.create(name="Nội thần kinh")
        cls.doctor_a = create_doctor(
            username="p5_doc_a", specialty=cls.specialty, phone="0978000001"
        )
        cls.doctor_b = create_doctor(
            username="p5_doc_b", specialty=cls.specialty, phone="0978000002"
        )
        cls.patient = create_user(
            username="p5_pat", phone="0978000003", with_patient_profile=True
        )

    def setUp(self):
        self.appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Chóng mặt",
            symptoms="Ghi chú cũ",
            diagnosis=self.disease_1,
        )
        Appointment.objects.filter(pk=self.appt.pk).update(
            updated_at=datetime(2026, 12, 28, 3, 15, 20, 654321, tzinfo=dt_timezone.utc)
        )
        self.appt.refresh_from_db()
        self.pat_id = str(self.patient.id)

    def _url(self, appt_id: int | None = None) -> str:
        return f"/appointments/{appt_id or self.appt.pk}/"

    def _raw_clean(self) -> dict:
        return {
            "msg-1": _fake_msg("msg-1", "Em đau đầu 4 ngày rồi", self.pat_id, _utc(1)),
            "msg-2": _fake_msg("msg-2", "Em không sốt", self.pat_id, _utc(2)),
        }

    def _draft_body(self, draft_id: int, ts: str, **overrides) -> dict:
        return {
            "symptoms": "Đau đầu 4 ngày",
            "updated_at": ts,
            "draft_id": draft_id,
            "selected_item_ids": ["findings:a1"],
            **overrides,
        }

    def test_manual_save_no_stream_and_preserves_unrelated_updates(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        draft, _ = _make_draft(self.appt, self.doctor_a.user)
        updated_at = self.client.get(self._url()).data["updated_at"]

        with patch(
            "medical_scribe.stream.inspect_sources",
            side_effect=AssertionError("Manual save must not call Stream"),
        ):
            r1 = self.client.patch(
                self._url(),
                {"symptoms": "Đau đầu vùng trán", "updated_at": updated_at},
                format="json",
            )
            self.assertEqual(r1.status_code, 200, r1.data)
            r2 = self.client.patch(
                self._url(),
                {"diagnosis": self.disease_2.pk, "updated_at": r1.data["updated_at"]},
                format="json",
            )
            self.assertEqual(r2.status_code, 200, r2.data)

        draft.refresh_from_db()
        self.assertEqual(draft.status, ConsultationDraft.Status.READY)

        scheduled = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.SCHEDULED,
        )
        r_status = self.client.patch(
            self._url(scheduled.pk),
            {"status": Appointment.AppointmentStatus.PENDING},
            format="json",
        )
        self.assertEqual(r_status.status_code, 200, r_status.data)

    def test_contract_validation(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        draft, _ = _make_draft(self.appt, self.doctor_a.user)
        ts = self.client.get(self._url()).data["updated_at"]

        bad_payloads = [
            {"symptoms": "Thiếu updated_at"},
            {"diagnosis": self.disease_2.pk},
            {"symptoms": "Đau đầu", "updated_at": "bad-ts"},
            {"symptoms": "Đau đầu", "updated_at": ts, "draft_id": draft.id},
            {
                "symptoms": "Đau đầu",
                "updated_at": ts,
                "selected_item_ids": ["findings:a1"],
            },
            {
                "diagnosis": self.disease_2.pk,
                "updated_at": ts,
                "draft_id": draft.id,
                "selected_item_ids": ["findings:a1"],
            },
            self._draft_body(draft.id, ts, symptoms="   "),
            self._draft_body(draft.id, ts, selected_item_ids=[]),
            self._draft_body(
                draft.id, ts, selected_item_ids=["findings:a1", "findings:a1"]
            ),
            self._draft_body(
                draft.id, ts, selected_item_ids=["unanswered_questions:q9"]
            ),
            self._draft_body(draft.id, ts, selected_item_ids=["unknown:x"]),
            self._draft_body(draft.id, ts, accept_new_messages="true"),
            self._draft_body(draft.id, ts, accept_new_messages="yes"),
            self._draft_body(draft.id, ts, accept_new_messages=1),
            self._draft_body(draft.id, ts, accept_new_messages=None),
        ]
        with patch(
            "medical_scribe.stream.inspect_sources",
            side_effect=AssertionError("Invalid payload must fail before Stream"),
        ):
            for payload in bad_payloads:
                res = self.client.patch(self._url(), payload, format="json")
                self.assertEqual(res.status_code, 400, f"{payload} -> {res.data}")

    def test_atomic_draft_approval_selection_immutability_and_version_isolation(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        v1, _ = _make_draft(self.appt, self.doctor_a.user, version=1)
        v2, _ = _make_draft(self.appt, self.doctor_a.user, version=2)
        orig_payload = v2.structured_payload
        ts = self.client.get(self._url()).data["updated_at"]
        depth = len(connection.savepoint_ids)

        def _fetch_unlocked(_appt):
            self.assertEqual(len(connection.savepoint_ids), depth)
            return self._raw_clean()

        final_text = "Triệu chứng:\n- Đau đầu 4 ngày (đã chỉnh sửa)"
        with patch(
            "medical_scribe.stream._fetch_raw_messages", side_effect=_fetch_unlocked
        ):
            res = self.client.patch(
                self._url(),
                {
                    "symptoms": final_text,
                    "diagnosis": self.disease_2.pk,
                    "updated_at": ts,
                    "draft_id": v2.id,
                    "selected_item_ids": ["findings:a1"],
                },
                format="json",
            )
        self.assertEqual(res.status_code, 200, res.data)

        self.appt.refresh_from_db()
        v1.refresh_from_db()
        v2.refresh_from_db()
        self.assertEqual(self.appt.symptoms, final_text)
        self.assertEqual(self.appt.diagnosis_id, self.disease_2.pk)
        self.assertEqual(v1.status, ConsultationDraft.Status.READY)
        self.assertEqual(v2.status, ConsultationDraft.Status.APPROVED)
        self.assertEqual(v2.selected_item_ids, ["findings:a1"])
        self.assertEqual(
            v2.deselected_item_ids, ["findings:b2", "unconfirmed_booking_details:c3"]
        )
        self.assertEqual(v2.saved_symptoms_snapshot, final_text)
        self.assertIsNotNone(v2.approved_at)
        self.assertEqual(v2.structured_payload, orig_payload)

        # Re-approving an APPROVED draft returns 409 draft_unavailable and keeps it immutable.
        res_again = self.client.patch(
            self._url(),
            {
                "symptoms": "Sửa lại",
                "updated_at": res.data["updated_at"],
                "draft_id": v2.id,
                "selected_item_ids": ["findings:b2"],
            },
            format="json",
        )
        self.assertEqual(res_again.status_code, 409)
        self.assertEqual(res_again.data["code"], "draft_unavailable")
        self.assertTrue(res_again.data["detail"])

    def test_atomic_rollback_on_draft_save_error(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        draft, _ = _make_draft(self.appt, self.doctor_a.user)
        orig_ts = self.appt.updated_at
        ts = self.client.get(self._url()).data["updated_at"]

        with (
            patch(
                "medical_scribe.stream._fetch_raw_messages",
                return_value=self._raw_clean(),
            ),
            patch.object(
                ConsultationDraft, "save", side_effect=RuntimeError("db fail")
            ),
        ):
            with self.assertRaises(RuntimeError):
                self.client.patch(
                    self._url(),
                    {
                        "symptoms": "Không được lưu",
                        "diagnosis": self.disease_2.pk,
                        "updated_at": ts,
                        "draft_id": draft.id,
                        "selected_item_ids": ["findings:a1"],
                    },
                    format="json",
                )

        self.appt.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(self.appt.symptoms, "Ghi chú cũ")
        self.assertEqual(self.appt.diagnosis_id, self.disease_1.pk)
        self.assertEqual(self.appt.updated_at, orig_ts)
        self.assertEqual(draft.status, ConsultationDraft.Status.READY)
        self.assertEqual(draft.saved_symptoms_snapshot, "")

    def test_version_conflict_on_stale_and_truncated_updated_at(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        ts = self.client.get(self._url()).data["updated_at"]
        truncated = self.appt.updated_at.replace(microsecond=654000).isoformat()

        r_trunc = self.client.patch(
            self._url(),
            {"symptoms": "Mất microsecond", "updated_at": truncated},
            format="json",
        )
        self.assertEqual(r_trunc.status_code, 409)
        self.assertEqual(r_trunc.data["code"], "version_conflict")

        # Frozen clock still advances updated_at so stale retry conflicts.
        with patch("django.utils.timezone.now", return_value=self.appt.updated_at):
            r_frozen = self.client.patch(
                self._url(),
                {"diagnosis": self.disease_2.pk, "updated_at": ts},
                format="json",
            )
        self.assertEqual(r_frozen.status_code, 200)
        self.assertNotEqual(r_frozen.data["updated_at"], ts)

        r_stale = self.client.patch(
            self._url(), {"symptoms": "Thiết bị cũ", "updated_at": ts}, format="json"
        )
        self.assertEqual(r_stale.status_code, 409)
        self.assertEqual(r_stale.data["code"], "version_conflict")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.symptoms, "Ghi chú cũ")

    def test_source_changed_rechecks_all_sources_and_keeps_deletion_redaction(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        draft, snaps = _make_draft(self.appt, self.doctor_a.user)
        snaps["m1"].source_status = DraftSourceSnapshot.SourceStatus.EDITED
        snaps["m1"].save(update_fields=["source_status"])
        Appointment.objects.filter(pk=self.appt.pk).update(reason="")
        ts = self.client.get(self._url()).data["updated_at"]

        raw = {
            "msg-1": _fake_msg(
                "msg-1",
                "Em đau đầu 4 ngày rồi",
                self.pat_id,
                _utc(1),
                updated_at=_utc(3),
            ),
            "msg-2": _fake_msg(
                "msg-2",
                "",
                self.pat_id,
                _utc(2),
                msg_type="deleted",
                deleted_at=_utc(4),
            ),
        }
        with patch("medical_scribe.stream._fetch_raw_messages", return_value=raw):
            res = self.client.patch(
                self._url(),
                {
                    "symptoms": "Đau đầu",
                    "updated_at": ts,
                    "draft_id": draft.id,
                    "selected_item_ids": ["findings:a1"],
                    "accept_new_messages": True,
                },
                format="json",
            )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data["code"], "source_changed")
        for ref in ("m2", "r1"):
            snaps[ref].refresh_from_db()
            self.assertEqual(
                snaps[ref].source_status, DraftSourceSnapshot.SourceStatus.DELETED
            )
            self.assertTrue(snaps[ref].content_redacted)
            self.assertEqual(snaps[ref].content_snapshot, "")
        draft.refresh_from_db()
        self.assertEqual(draft.status, ConsultationDraft.Status.READY)

    def test_source_unverified_and_new_messages_codes(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        draft, snaps = _make_draft(self.appt, self.doctor_a.user)
        ts = self.client.get(self._url()).data["updated_at"]
        body = {
            "symptoms": "Đau đầu 4 ngày",
            "updated_at": ts,
            "draft_id": draft.id,
            "selected_item_ids": ["findings:a1"],
        }

        with patch(
            "medical_scribe.stream._fetch_raw_messages",
            side_effect=stream.StreamReadError("offline", retryable=True),
        ):
            r_unv = self.client.patch(
                self._url(), {**body, "accept_new_messages": True}, format="json"
            )
        self.assertEqual(r_unv.status_code, 409)
        self.assertEqual(r_unv.data["code"], "source_unverified")
        snaps["m1"].refresh_from_db()
        self.assertFalse(snaps["m1"].content_redacted)

        raw_new = {
            **self._raw_clean(),
            "msg-3": _fake_msg("msg-3", "Em hơi buồn nôn", self.pat_id, _utc(7)),
        }
        with patch("medical_scribe.stream._fetch_raw_messages", return_value=raw_new):
            r_new = self.client.patch(self._url(), body, format="json")
            self.assertEqual(r_new.status_code, 409)
            self.assertEqual(r_new.data["code"], "new_messages")

            r_ok = self.client.patch(
                self._url(), {**body, "accept_new_messages": True}, format="json"
            )
            self.assertEqual(r_ok.status_code, 200, r_ok.data)
        draft.refresh_from_db()
        self.assertEqual(draft.status, ConsultationDraft.Status.APPROVED)

    def test_draft_unavailable_and_authorization_and_status_checks(self):
        self.client.force_authenticate(user=self.doctor_a.user)
        dismissed, _ = _make_draft(
            self.appt,
            self.doctor_a.user,
            version=1,
            status=ConsultationDraft.Status.DISMISSED,
        )
        ready, _ = _make_draft(self.appt, self.doctor_a.user, version=2)
        other_appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor_a,
            status=Appointment.AppointmentStatus.PENDING,
        )
        other_draft, _ = _make_draft(other_appt, self.doctor_a.user, version=1)
        ts = self.client.get(self._url()).data["updated_at"]

        for bad_id in (dismissed.id, other_draft.id, 999999):
            res = self.client.patch(
                self._url(), self._draft_body(bad_id, ts), format="json"
            )
            self.assertEqual(res.status_code, 409)
            self.assertEqual(res.data["code"], "draft_unavailable")

        # Superuser doctor is denied 403 before draft lookup (even for missing draft_id).
        self.doctor_a.user.is_superuser = True
        self.assertEqual(
            self.client.patch(
                self._url(), self._draft_body(999999, ts), format="json"
            ).status_code,
            403,
        )
        self.doctor_a.user.is_superuser = False

        # Concurrent dismiss during Stream check rolls back appointment update.
        def _dismiss_mid(_appt):
            ConsultationDraft.objects.filter(pk=ready.pk).update(
                status=ConsultationDraft.Status.DISMISSED
            )
            return self._raw_clean()

        with patch(
            "medical_scribe.stream._fetch_raw_messages", side_effect=_dismiss_mid
        ):
            r_mid = self.client.patch(
                self._url(),
                self._draft_body(ready.id, ts, symptoms="Sẽ rollback"),
                format="json",
            )
        self.assertEqual(r_mid.status_code, 409)
        self.assertEqual(r_mid.data["code"], "draft_unavailable")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.symptoms, "Ghi chú cũ")

        # Concurrent reassignment before conditional write raises PermissionDenied (403).
        ConsultationDraft.objects.filter(pk=ready.pk).update(
            status=ConsultationDraft.Status.READY
        )
        stale_appt = Appointment.objects.get(pk=self.appt.pk)
        Appointment.objects.filter(pk=self.appt.pk).update(doctor=self.doctor_b)
        with self.assertRaises(PermissionDenied):
            appointment_service.update_appointment(
                appointment=stale_appt,
                actor=self.doctor_a.user,
                symptoms="Reassigned",
                has_symptoms=True,
                expected_updated_at=stale_appt.updated_at,
            )

        # Reassigned doctor cannot approve original doctor's draft (403).
        self.client.force_authenticate(user=self.doctor_b.user)
        self.assertEqual(
            self.client.patch(
                self._url(), self._draft_body(ready.id, ts), format="json"
            ).status_code,
            403,
        )
        Appointment.objects.filter(pk=self.appt.pk).update(doctor=self.doctor_a)

        self.client.force_authenticate(user=self.patient)
        self.assertEqual(
            self.client.patch(
                self._url(), self._draft_body(ready.id, ts), format="json"
            ).status_code,
            403,
        )

        # Non-PENDING status blocks both manual and draft saves (400).
        Appointment.objects.filter(pk=self.appt.pk).update(
            status=Appointment.AppointmentStatus.COMPLETED
        )
        self.client.force_authenticate(user=self.doctor_a.user)
        self.assertEqual(
            self.client.patch(
                self._url(), {"symptoms": "Done", "updated_at": ts}, format="json"
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.patch(
                self._url(), self._draft_body(ready.id, ts), format="json"
            ).status_code,
            400,
        )


@requires_real_row_locking
@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class Phase5SaveConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.disease_1, _ = ensure_default_lookup_rows()
        self.specialty = Specialty.objects.create(name="Nội tổng quát")
        self.doctor = create_doctor(
            username="p5_conc_doc", specialty=self.specialty, phone="0979000001"
        )
        self.patient = create_user(
            username="p5_conc_pat", phone="0979000002", with_patient_profile=True
        )
        self.appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Chóng mặt",
            symptoms="Ban đầu",
            diagnosis=self.disease_1,
        )

    def test_concurrent_manual_and_draft_saves_allow_only_one(self):
        draft, _ = _make_draft(self.appt, self.doctor.user)
        base_ts = self.appt.updated_at
        raw = {
            "msg-1": _fake_msg(
                "msg-1", "Em đau đầu 4 ngày rồi", str(self.patient.id), _utc(1)
            ),
            "msg-2": _fake_msg("msg-2", "Em không sốt", str(self.patient.id), _utc(2)),
        }

        with patch("medical_scribe.stream._fetch_raw_messages", return_value=raw):
            outcomes = run_concurrently(
                [
                    lambda: appointment_service.update_appointment(
                        appointment=Appointment.objects.get(pk=self.appt.pk),
                        actor=self.doctor.user,
                        symptoms="Thiết bị A (draft)",
                        has_symptoms=True,
                        expected_updated_at=base_ts,
                        draft_id=draft.id,
                        selected_item_ids=["findings:a1"],
                    ),
                    lambda: appointment_service.update_appointment(
                        appointment=Appointment.objects.get(pk=self.appt.pk),
                        actor=self.doctor.user,
                        symptoms="Thiết bị B (manual)",
                        has_symptoms=True,
                        expected_updated_at=base_ts,
                    ),
                ]
            )

        successes = [v for ok, v in outcomes if ok]
        failures = [v for ok, v in outcomes if not ok]
        self.assertEqual(len(successes), 1, outcomes)
        self.assertEqual(len(failures), 1, outcomes)
        self.assertIsInstance(failures[0], ConflictError)
        self.assertEqual(failures[0].detail["code"], "version_conflict")

        self.appt.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(self.appt.symptoms, successes[0].symptoms)
        expected_draft_status = (
            ConsultationDraft.Status.APPROVED
            if self.appt.symptoms == "Thiết bị A (draft)"
            else ConsultationDraft.Status.READY
        )
        self.assertEqual(draft.status, expected_draft_status)
