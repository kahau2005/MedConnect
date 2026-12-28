from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from getstream.exceptions import (
    StreamApiException,
    StreamRateLimitException,
    StreamTransportException,
)
from getstream.models import MessagePaginationParams

from medconnectapp.models import Appointment, Specialty, User
from medconnectapp.tests.helpers import (
    create_appointment,
    create_doctor,
    create_user,
    ensure_default_lookup_rows,
)
from medical_scribe import stream
from medical_scribe.exceptions import ScribeScopeError
from medical_scribe.models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
    booking_reason_external_id,
)


def _utc(minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 28, 1, minute, second, tzinfo=dt_timezone.utc)


def _fake_msg(
    msg_id: str,
    text: str,
    sender_id: str | None,
    created_at: datetime | str,
    *,
    updated_at: datetime | str | None = None,
    msg_type: str = "regular",
    deleted_at: datetime | str | None = None,
    attachments: list | None = None,
):
    return SimpleNamespace(
        id=msg_id,
        text=text,
        user=SimpleNamespace(id=sender_id) if sender_id is not None else None,
        created_at=created_at,
        updated_at=updated_at if updated_at is not None else created_at,
        type=msg_type,
        deleted_at=deleted_at,
        attachments=attachments or [],
    )


class _FakeChannel:
    def __init__(
        self,
        channel_type: str,
        channel_id: str,
        pages: list,
        *,
        custom: dict | None = None,
        on_call=None,
        resp_type: str | None = None,
        resp_id: str | None = None,
        resp_cid: str | None = None,
    ):
        self.channel_type = channel_type
        self.channel_id = channel_id
        self.pages = pages
        self.custom = custom
        self.on_call = on_call
        self.resp_type = resp_type or channel_type
        self.resp_id = resp_id or channel_id
        self.resp_cid = resp_cid or f"{channel_type}:{channel_id}"
        self.calls: list[dict] = []

    def get_or_create(self, **kwargs):
        self.calls.append(kwargs)
        if self.on_call is not None:
            self.on_call(kwargs)
        page_index = len(self.calls) - 1
        entry = self.pages[page_index] if page_index < len(self.pages) else []
        if isinstance(entry, Exception):
            raise entry
        return SimpleNamespace(
            data=SimpleNamespace(
                channel=SimpleNamespace(
                    type=self.resp_type,
                    id=self.resp_id,
                    cid=self.resp_cid,
                    custom=self.custom,
                ),
                messages=entry,
            )
        )


class _FakeStreamClient:
    def __init__(self, appointment_id: int, pages: list, **channel_kwargs):
        self.appointment_id = appointment_id
        self.pages = pages
        self.channel_kwargs = channel_kwargs
        self.upsert_called = False
        self.channels: list[_FakeChannel] = []
        self.chat = SimpleNamespace(channel=self._make_channel)

    def upsert_users(self, *args, **kwargs):
        self.upsert_called = True
        raise AssertionError("upsert_users must never be called when reading")

    def _make_channel(self, channel_type: str, channel_id: str) -> _FakeChannel:
        custom = self.channel_kwargs.pop(
            "custom", {"appointment_id": self.appointment_id}
        )
        ch = _FakeChannel(
            channel_type,
            channel_id,
            self.pages,
            custom=custom,
            **self.channel_kwargs,
        )
        self.channels.append(ch)
        return ch


class StreamIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="stream_doc", specialty=cls.specialty, phone="0975000001"
        )
        cls.other_doctor = create_doctor(
            username="stream_other_doc", specialty=cls.specialty, phone="0975000002"
        )
        cls.patient = create_user(
            username="stream_pat", phone="0975000003", with_patient_profile=True
        )
        cls.outsider = create_user(
            username="stream_outsider", phone="0975000004", role=User.UserRole.PATIENT
        )

    def setUp(self):
        self.appointment = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            reason="Đau đầu 2 ngày",
        )
        self.doc_id = str(self.doctor.user_id)
        self.pat_id = str(self.patient.id)

    def _make_draft(
        self,
        *,
        status: str = ConsultationDraft.Status.READY,
        with_origin_request: bool = True,
        origin_created_at: datetime | None = None,
        draft_created_at: datetime | None = None,
        version_number: int = 1,
    ) -> ConsultationDraft:
        origin = None
        if with_origin_request:
            origin = DraftGenerationRequest.objects.create(
                appointment=self.appointment,
                requested_by=self.doctor.user,
                idempotency_key=f"idem-{version_number}",
            )
            if origin_created_at is not None:
                DraftGenerationRequest.objects.filter(pk=origin.pk).update(
                    created_at=origin_created_at
                )
                origin.refresh_from_db()

        draft = ConsultationDraft.objects.create(
            appointment=self.appointment,
            created_by=self.doctor.user,
            origin_request=origin,
            version_number=version_number,
        )
        if origin is not None:
            origin.status = DraftGenerationRequest.Status.PROCESSING
            origin.save(update_fields=["status"])
            origin.status = DraftGenerationRequest.Status.SUCCEEDED
            origin.result_draft = draft
            origin.save(update_fields=["status", "result_draft"])
        if draft_created_at is not None:
            ConsultationDraft.objects.filter(pk=draft.pk).update(
                created_at=draft_created_at
            )
            draft.refresh_from_db()

        if status != ConsultationDraft.Status.READY:
            draft.status = status
            draft.save(update_fields=["status"])
        return draft

    def test_read_messages_paging_filters_roles_and_no_upsert(self):
        m1 = _fake_msg("m1", "Em đau đầu", self.pat_id, _utc(1))
        m2 = _fake_msg("m2", "system note", self.doc_id, _utc(2), msg_type="system")
        m3 = _fake_msg(
            "m3", "Có sốt không?", self.doc_id, _utc(3), attachments=[{"type": "image"}]
        )
        m4 = _fake_msg("m4", "", self.pat_id, _utc(4), attachments=[{"type": "image"}])
        m5 = _fake_msg("m5", "tin ngoài luồng", str(self.outsider.id), _utc(5))
        m6 = _fake_msg(
            "m6",
            "Không sốt",
            self.pat_id,
            _utc(6),
            updated_at=_utc(7),
        )
        m7 = _fake_msg("m7", "đã xóa", self.pat_id, _utc(8), deleted_at=_utc(9))
        m8 = _fake_msg("m8", "missing sender", None, _utc(10))

        fake_client = _FakeStreamClient(
            self.appointment.id,
            [[m6, m7, m8], [m3, m4, m5], [m1, m2]],
        )
        with (
            patch("medconnectapp.utils.get_chat_client", return_value=fake_client),
            patch.object(stream, "DEFAULT_PAGE_SIZE", 3),
        ):
            messages = stream.read_messages(self.appointment)

        self.assertFalse(fake_client.upsert_called)
        ch = fake_client.channels[0]
        self.assertEqual(ch.channel_type, "messaging")
        self.assertEqual(ch.channel_id, f"appointment_{self.appointment.id + 700}")
        for call in ch.calls:
            self.assertNotIn("data", call)
            self.assertTrue(call["state"])
            self.assertIsInstance(call["messages"], MessagePaginationParams)
        self.assertIsNone(ch.calls[0]["messages"].id_lt)
        self.assertEqual(ch.calls[1]["messages"].id_lt, "m6")
        self.assertEqual(ch.calls[2]["messages"].id_lt, "m3")

        self.assertEqual(
            messages,
            [
                {
                    "id": "m1",
                    "text": "Em đau đầu",
                    "role": "PATIENT",
                    "sender_id": self.pat_id,
                    "created_at": _utc(1).isoformat(),
                    "updated_at": _utc(1).isoformat(),
                },
                {
                    "id": "m3",
                    "text": "Có sốt không?",
                    "role": "DOCTOR",
                    "sender_id": self.doc_id,
                    "created_at": _utc(3).isoformat(),
                    "updated_at": _utc(3).isoformat(),
                },
                {
                    "id": "m6",
                    "text": "Không sốt",
                    "role": "PATIENT",
                    "sender_id": self.pat_id,
                    "created_at": _utc(6).isoformat(),
                    "updated_at": _utc(7).isoformat(),
                },
            ],
        )

    def test_read_messages_fails_closed_on_metadata_mismatch_and_page_limits(self):
        for bad_custom in (
            None,
            {},
            {"appointment_id": self.appointment.id + 1},
            {"appointment_id": True},
        ):
            fake_client = _FakeStreamClient(
                self.appointment.id, [[]], custom=bad_custom
            )
            with patch("medconnectapp.utils.get_chat_client", return_value=fake_client):
                with self.assertRaises(stream.StreamReadError) as ctx:
                    stream.read_messages(self.appointment)
                self.assertFalse(ctx.exception.retryable)

        page1 = [
            _fake_msg("m1", "a", self.pat_id, _utc(1)),
            _fake_msg("m2", "b", self.pat_id, _utc(2)),
        ]
        page2 = [
            _fake_msg("m3", "c", self.pat_id, _utc(3)),
            _fake_msg("m4", "d", self.pat_id, _utc(4)),
        ]
        fake_bounded = _FakeStreamClient(self.appointment.id, [page1, page2])
        with (
            patch("medconnectapp.utils.get_chat_client", return_value=fake_bounded),
            patch.object(stream, "DEFAULT_PAGE_SIZE", 2),
            patch.object(stream, "MAX_PAGES", 1),
        ):
            with self.assertRaises(stream.StreamReadError) as ctx:
                stream.read_messages(self.appointment)
            self.assertFalse(ctx.exception.retryable)

        fake_stalled = _FakeStreamClient(self.appointment.id, [page1, page1])
        with (
            patch("medconnectapp.utils.get_chat_client", return_value=fake_stalled),
            patch.object(stream, "DEFAULT_PAGE_SIZE", 2),
        ):
            with self.assertRaises(stream.StreamReadError) as ctx:
                stream.read_messages(self.appointment)
            self.assertFalse(ctx.exception.retryable)

    def test_read_messages_classifies_retryable_errors_without_leaking_text(self):
        cases = [
            (StreamRateLimitException(status_code=429, message="rate limit"), True),
            (StreamTransportException("timeout", "secret-symptom timeout"), True),
            (StreamApiException(status_code=503, message="secret-symptom 503"), True),
            (StreamApiException(status_code=403, message="secret-symptom 403"), False),
            (TimeoutError("secret-symptom timed out"), True),
        ]
        for exc, expected_retryable in cases:
            fake_client = _FakeStreamClient(self.appointment.id, [exc])
            with patch("medconnectapp.utils.get_chat_client", return_value=fake_client):
                with self.assertRaises(stream.StreamReadError) as ctx:
                    stream.read_messages(self.appointment)
                self.assertEqual(ctx.exception.retryable, expected_retryable)
                self.assertNotIn("secret-symptom", str(ctx.exception))

    def test_inspect_sources_current_and_new_messages_cutoff(self):
        draft = self._make_draft(
            origin_created_at=_utc(5),
            draft_created_at=_utc(10),
        )
        DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="r1",
            source_type=DraftSourceSnapshot.SourceType.BOOKING_REASON,
            external_source_id=booking_reason_external_id(self.appointment.id),
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=self.appointment.created_at,
            content_snapshot=self.appointment.reason,
        )
        DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-1",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(6),
            source_version=_utc(6).isoformat(),
            content_snapshot="Đau đầu 3 ngày",
        )
        messages = [
            _fake_msg("msg-1", "Đau đầu 3 ngày", self.pat_id, _utc(6)),
            _fake_msg("msg-2", "Có chóng mặt thêm", self.pat_id, _utc(7)),
            _fake_msg("msg-3", "sys", self.doc_id, _utc(8), msg_type="system"),
            _fake_msg("msg-4", "outsider", str(self.outsider.id), _utc(9)),
        ]
        fake_client = _FakeStreamClient(self.appointment.id, [messages])
        with patch("medconnectapp.utils.get_chat_client", return_value=fake_client):
            result = stream.inspect_sources(draft, actor=self.doctor.user)

        self.assertEqual(result["freshness"], "NEW_MESSAGES")
        self.assertEqual(
            result["new_messages"],
            [
                {
                    "text": "Có chóng mặt thêm",
                    "role": "PATIENT",
                    "created_at": _utc(7).isoformat(),
                }
            ],
        )
        self.assertEqual(
            result["sources"],
            [
                {
                    "ref": "m1",
                    "text": "Đau đầu 3 ngày",
                    "role": "PATIENT",
                    "created_at": _utc(6).isoformat(),
                    "status": "CURRENT",
                },
                {
                    "ref": "r1",
                    "text": "Đau đầu 2 ngày",
                    "role": "PATIENT",
                    "created_at": self.appointment.created_at.astimezone(
                        dt_timezone.utc
                    ).isoformat(),
                    "status": "CURRENT",
                },
            ],
        )

        # Fallback to draft.created_at when origin_request is None
        draft_no_origin = self._make_draft(
            with_origin_request=False,
            draft_created_at=_utc(10),
            version_number=2,
        )
        fake_client2 = _FakeStreamClient(self.appointment.id, [messages])
        with patch("medconnectapp.utils.get_chat_client", return_value=fake_client2):
            result2 = stream.inspect_sources(draft_no_origin, actor=self.doctor.user)
        self.assertEqual(result2["freshness"], "CURRENT")
        self.assertEqual(result2["new_messages"], [])

    def test_inspect_sources_normalizes_nfc_and_whitespace_without_false_edit(self):
        draft = self._make_draft(origin_created_at=_utc(10))
        self.appointment.reason = "  Đau đa\u0302\u0300u\r\n2 ngày  "
        self.appointment.save(update_fields=["reason"])
        DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="r1",
            source_type=DraftSourceSnapshot.SourceType.BOOKING_REASON,
            external_source_id=booking_reason_external_id(self.appointment.id),
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=self.appointment.created_at,
            content_snapshot="Đau đầu\n2 ngày",
        )
        DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-nfc",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Đau đầu\nnhẹ",
        )
        fake_msgs = [
            _fake_msg(
                "msg-nfc",
                "  Đau đa\u0302\u0300u\r\nnhẹ  ",
                self.pat_id,
                _utc(2),
            )
        ]
        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(self.appointment.id, [fake_msgs]),
        ):
            result = stream.inspect_sources(draft, actor=self.doctor.user)

        self.assertEqual(result["freshness"], "CURRENT")
        self.assertTrue(all(s["status"] == "CURRENT" for s in result["sources"]))

    def test_inspect_sources_detects_edit_and_redacts_deleted_unapproved_only(self):
        ready_draft = self._make_draft(
            status=ConsultationDraft.Status.READY,
            origin_created_at=_utc(10),
            version_number=1,
        )
        s_edit = DraftSourceSnapshot.objects.create(
            draft=ready_draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-edit",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Đau nhẹ",
        )
        s_del = DraftSourceSnapshot.objects.create(
            draft=ready_draft,
            source_ref="m2",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-del",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(3),
            source_version=_utc(3).isoformat(),
            content_snapshot="Có buồn nôn",
        )
        s_reason = DraftSourceSnapshot.objects.create(
            draft=ready_draft,
            source_ref="r1",
            source_type=DraftSourceSnapshot.SourceType.BOOKING_REASON,
            external_source_id=booking_reason_external_id(self.appointment.id),
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=self.appointment.created_at,
            content_snapshot=self.appointment.reason,
        )

        approved_draft = self._make_draft(
            status=ConsultationDraft.Status.APPROVED,
            origin_created_at=_utc(10),
            version_number=2,
        )
        a_del = DraftSourceSnapshot.objects.create(
            draft=approved_draft,
            source_ref="m2",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-del",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(3),
            source_version=_utc(3).isoformat(),
            content_snapshot="Có buồn nôn",
        )

        self.appointment.reason = "Đau đầu dữ dội"
        self.appointment.save(update_fields=["reason"])

        fake_msgs = [
            _fake_msg("msg-edit", "Đau nhẹ", self.pat_id, _utc(2), updated_at=_utc(4)),
            _fake_msg(
                "msg-del",
                "",
                self.pat_id,
                _utc(3),
                msg_type="deleted",
                deleted_at=_utc(5),
            ),
        ]
        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(self.appointment.id, [fake_msgs]),
        ):
            res_ready = stream.inspect_sources(ready_draft, actor=self.doctor.user)

        self.assertEqual(res_ready["freshness"], "CHANGED")
        s_edit.refresh_from_db()
        s_del.refresh_from_db()
        s_reason.refresh_from_db()
        self.assertEqual(s_edit.source_status, DraftSourceSnapshot.SourceStatus.EDITED)
        self.assertEqual(s_edit.content_snapshot, "Đau nhẹ")
        self.assertEqual(s_del.source_status, DraftSourceSnapshot.SourceStatus.DELETED)
        self.assertTrue(s_del.content_redacted)
        self.assertEqual(s_del.content_snapshot, "")
        self.assertEqual(
            s_reason.source_status, DraftSourceSnapshot.SourceStatus.EDITED
        )

        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(self.appointment.id, [fake_msgs]),
        ):
            res_approved = stream.inspect_sources(
                approved_draft, actor=self.doctor.user
            )

        self.assertEqual(res_approved["freshness"], "CHANGED")
        a_del.refresh_from_db()
        self.assertEqual(a_del.source_status, DraftSourceSnapshot.SourceStatus.DELETED)
        self.assertFalse(a_del.content_redacted)
        self.assertEqual(a_del.content_snapshot, "Có buồn nôn")
        self.assertEqual(res_approved["sources"][0]["text"], "Có buồn nôn")

    def test_inspect_sources_unavailable_or_missing_never_marks_deleted(self):
        draft = self._make_draft(origin_created_at=_utc(10))
        snap = DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-missing",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Đau bụng",
        )

        # Network error -> UNVERIFIED, no deletion, no redaction
        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(
                self.appointment.id,
                [StreamTransportException("connection_reset", "offline")],
            ),
        ):
            res_err = stream.inspect_sources(draft, actor=self.doctor.user)
        self.assertEqual(res_err["freshness"], "UNVERIFIED")
        self.assertEqual(res_err["new_messages"], [])
        snap.refresh_from_db()
        self.assertEqual(snap.source_status, DraftSourceSnapshot.SourceStatus.CURRENT)
        self.assertFalse(snap.content_redacted)

        # Missing from complete channel read without deletion evidence -> UNVERIFIED
        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(self.appointment.id, [[]]),
        ):
            res_missing = stream.inspect_sources(draft, actor=self.doctor.user)
        self.assertEqual(res_missing["freshness"], "UNVERIFIED")
        snap.refresh_from_db()
        self.assertEqual(snap.source_status, DraftSourceSnapshot.SourceStatus.CURRENT)
        self.assertFalse(snap.content_redacted)

    def test_inspect_sources_no_lock_over_network_and_rechecks_under_lock(self):
        draft = self._make_draft(origin_created_at=_utc(10))
        snap = DraftSourceSnapshot.objects.create(
            draft=draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-del",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Sốt nhẹ",
        )

        initial_savepoint_depth = len(connection.savepoint_ids)

        def _check_unlocked_and_approve(_kwargs):
            # TestCase wraps each test in an outer atomic block; verify no inner
            # atomic block (savepoint) is opened while calling Stream.
            self.assertEqual(len(connection.savepoint_ids), initial_savepoint_depth)
            draft_row = ConsultationDraft.objects.get(pk=draft.pk)
            draft_row.status = ConsultationDraft.Status.APPROVED
            draft_row.save(update_fields=["status"])

        deleted_msg = _fake_msg(
            "msg-del", "", self.pat_id, _utc(2), msg_type="deleted", deleted_at=_utc(4)
        )
        fake_client = _FakeStreamClient(
            self.appointment.id,
            [[deleted_msg]],
            on_call=_check_unlocked_and_approve,
        )
        with patch("medconnectapp.utils.get_chat_client", return_value=fake_client):
            res = stream.inspect_sources(draft, actor=self.doctor.user)

        # Concurrent approval won -> snapshot marked DELETED but content preserved
        self.assertEqual(res["freshness"], "CHANGED")
        snap.refresh_from_db()
        self.assertEqual(snap.source_status, DraftSourceSnapshot.SourceStatus.DELETED)
        self.assertFalse(snap.content_redacted)
        self.assertEqual(snap.content_snapshot, "Sốt nhẹ")

        # Permission revoked mid-flight -> denied, no redaction
        draft2 = self._make_draft(origin_created_at=_utc(10), version_number=2)
        snap2 = DraftSourceSnapshot.objects.create(
            draft=draft2,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-del",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Ho khan",
        )

        def _revoke(_kwargs):
            Appointment.objects.filter(pk=self.appointment.pk).update(active=False)

        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(
                self.appointment.id, [[deleted_msg]], on_call=_revoke
            ),
        ):
            with self.assertRaises(ScribeScopeError):
                stream.inspect_sources(draft2, actor=self.doctor.user)

        snap2.refresh_from_db()
        self.assertEqual(snap2.source_status, DraftSourceSnapshot.SourceStatus.CURRENT)
        self.assertFalse(snap2.content_redacted)
        self.assertEqual(snap2.content_snapshot, "Ho khan")

        # Actor deactivated mid-flight -> DB recheck under lock denies, no redaction
        draft3 = self._make_draft(origin_created_at=_utc(10), version_number=3)
        snap3 = DraftSourceSnapshot.objects.create(
            draft=draft3,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="msg-del",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            source_timestamp=_utc(2),
            source_version=_utc(2).isoformat(),
            content_snapshot="Đau họng",
        )
        Appointment.objects.filter(pk=self.appointment.pk).update(active=True)

        def _deactivate_actor(_kwargs):
            User.objects.filter(pk=self.doctor.user_id).update(is_active=False)

        with patch(
            "medconnectapp.utils.get_chat_client",
            return_value=_FakeStreamClient(
                self.appointment.id, [[deleted_msg]], on_call=_deactivate_actor
            ),
        ):
            with self.assertRaises(ScribeScopeError):
                stream.inspect_sources(draft3, actor=self.doctor.user)

        snap3.refresh_from_db()
        self.assertEqual(snap3.source_status, DraftSourceSnapshot.SourceStatus.CURRENT)
        self.assertFalse(snap3.content_redacted)
        User.objects.filter(pk=self.doctor.user_id).update(is_active=True)

        # Wrong doctor and None actor denied immediately
        with self.assertRaises(ScribeScopeError):
            stream.inspect_sources(draft, actor=self.other_doctor.user)
        with self.assertRaises(ScribeScopeError):
            stream.inspect_sources(draft, actor=None)

        # Check RFC3339Nano parsing helper and non-regression of timedelta offset
        parsed = stream._to_utc("2026-12-28T01:02:03.123456789Z")
        self.assertEqual(
            parsed,
            datetime(2026, 12, 28, 1, 2, 3, 123456, tzinfo=dt_timezone.utc),
        )

        assert parsed is not None
        self.assertLess(parsed - timedelta(seconds=1), parsed)
