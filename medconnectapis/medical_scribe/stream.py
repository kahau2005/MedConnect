from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import datetime
from datetime import timezone as dt_timezone
from typing import Any

from django.db import transaction
from getstream.exceptions import (
    StreamApiException,
    StreamException,
    StreamRateLimitException,
    StreamTransportException,
)
from getstream.models import MessagePaginationParams

from medconnectapp import utils
from medconnectapp.models import Appointment, User

from .ai.normalize import _normalize_text
from .exceptions import ScribeError, ScribeScopeError
from .models import ConsultationDraft, DraftSourceSnapshot
from .permissions import can_view_draft

logger = logging.getLogger(__name__)

CHANNEL_TYPE = "messaging"
CHANNEL_ID_OFFSET = 700
DEFAULT_PAGE_SIZE = 100
MAX_PAGES = 20

_ALLOWED_TYPES = frozenset({"regular", "reply"})
_FRAC_RE = re.compile(r"(\.\d{6})\d+")
_CURRENT = DraftSourceSnapshot.SourceStatus.CURRENT
_EDITED = DraftSourceSnapshot.SourceStatus.EDITED
_DELETED = DraftSourceSnapshot.SourceStatus.DELETED
_RANK: dict[str, int] = {_CURRENT: 0, _EDITED: 1, _DELETED: 2}
_STREAM_ERRORS = (StreamException, TimeoutError, ConnectionError, OSError)


class StreamReadError(ScribeError):
    """Raised when reading appointment messages from Stream fails."""

    def __init__(
        self,
        message: str = "Failed to read Stream messages.",
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = bool(retryable)


def _clean_text(value: Any) -> str:
    return _normalize_text(value) if isinstance(value, str) else ""


def _to_utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        raw = _FRAC_RE.sub(r"\1", f"{raw[:-1]}+00:00" if raw.endswith("Z") else raw)
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return (
        value.replace(tzinfo=dt_timezone.utc)
        if value.tzinfo is None
        else value.astimezone(dt_timezone.utc)
    )


def _required_utc(value: Any, label: str) -> datetime:
    parsed = _to_utc(value)
    if parsed is None:
        raise StreamReadError(f"Stream message is missing a valid {label} timestamp.")
    return parsed


def _participant_ids(appointment: Appointment) -> tuple[str, str]:
    if appointment.doctor_id is None or appointment.user_id is None:
        raise StreamReadError("Appointment participants are incomplete.")
    doc_id, pat_id = str(appointment.doctor_id), str(appointment.user_id)
    if doc_id == pat_id:
        raise StreamReadError("Ambiguous appointment participant IDs.")
    return doc_id, pat_id


def _is_deleted(raw_msg: Any) -> bool:
    return getattr(raw_msg, "type", None) == "deleted" or bool(
        getattr(raw_msg, "deleted_at", None)
    )


def _msg_id(raw_msg: Any) -> str:
    msg_id = getattr(raw_msg, "id", None)
    if not isinstance(msg_id, str) or not msg_id.strip():
        raise StreamReadError("Stream message is missing a valid id.")
    return msg_id


def _classify_error(exc: Exception) -> StreamReadError:
    if isinstance(exc, (StreamRateLimitException, StreamTransportException)):
        return StreamReadError(
            "Stream service temporarily unavailable.", retryable=True
        )
    if isinstance(exc, StreamApiException):
        code = exc.status_code or 0
        return StreamReadError(
            f"Stream API returned HTTP {code}.",
            retryable=(code == 429 or code >= 500),
        )
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return StreamReadError("Network error while reading Stream.", retryable=True)
    return StreamReadError("Stream read failed.")


def _verify_channel_metadata(
    meta: Any, appointment_id: int, channel_id: str, required: bool
) -> None:
    if meta is None:
        if required:
            raise StreamReadError("Stream response is missing channel metadata.")
        return
    for attr, expected in (
        ("type", CHANNEL_TYPE),
        ("id", channel_id),
        ("cid", f"{CHANNEL_TYPE}:{channel_id}"),
    ):
        val = getattr(meta, attr, None)
        if val and val != expected:
            raise StreamReadError(f"Stream channel {attr} does not match appointment.")
    custom = getattr(meta, "custom", None)
    appt_id = custom.get("appointment_id") if isinstance(custom, Mapping) else None
    if isinstance(appt_id, bool) or appt_id != appointment_id:
        raise StreamReadError("Stream channel metadata does not match appointment.")


def _fetch_raw_messages(appointment: Appointment) -> dict[str, Any]:
    channel_id = f"appointment_{appointment.id + CHANNEL_ID_OFFSET}"
    try:
        channel = utils.get_chat_client().chat.channel(CHANNEL_TYPE, channel_id)
    except _STREAM_ERRORS as exc:
        raise _classify_error(exc) from exc

    raw_by_id: dict[str, Any] = {}
    seen_cursors: set[str] = set()
    cursor: str | None = None

    for page_index in range(MAX_PAGES):
        params = (
            MessagePaginationParams(limit=DEFAULT_PAGE_SIZE)
            if cursor is None
            else MessagePaginationParams(limit=DEFAULT_PAGE_SIZE, id_lt=cursor)
        )
        try:
            response = channel.get_or_create(state=True, messages=params)
        except _STREAM_ERRORS as exc:
            raise _classify_error(exc) from exc

        data = getattr(response, "data", None)
        if data is None:
            raise StreamReadError("Malformed Stream channel response.")
        _verify_channel_metadata(
            getattr(data, "channel", None),
            appointment.id,
            channel_id,
            required=(page_index == 0),
        )
        page = getattr(data, "messages", None)
        if not isinstance(page, (list, tuple)):
            raise StreamReadError("Stream response messages field is invalid.")
        if not page:
            break

        new_count = 0
        for raw_msg in page:
            mid = _msg_id(raw_msg)
            prev = raw_by_id.get(mid)
            if prev is None:
                raw_by_id[mid] = raw_msg
                new_count += 1
            else:
                cand_dt = _to_utc(
                    getattr(raw_msg, "updated_at", None)
                    or getattr(raw_msg, "created_at", None)
                )
                prev_dt = _to_utc(
                    getattr(prev, "updated_at", None)
                    or getattr(prev, "created_at", None)
                )
                if cand_dt is None or prev_dt is None or cand_dt >= prev_dt:
                    raw_by_id[mid] = raw_msg

        if len(page) < DEFAULT_PAGE_SIZE:
            break
        if page_index == MAX_PAGES - 1:
            raise StreamReadError("Stream message pagination exceeded safe page limit.")
        if new_count == 0:
            raise StreamReadError("Stream pagination returned no new messages.")

        dated = [(_to_utc(getattr(m, "created_at", None)), _msg_id(m)) for m in page]
        next_cursor = (
            min(dated)[1]
            if all(dt is not None for dt, _ in dated)
            else _msg_id(page[0])
        )
        if not next_cursor or next_cursor == cursor or next_cursor in seen_cursors:
            raise StreamReadError("Stream pagination cursor did not advance.")
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    return raw_by_id


def _normalize_msg(
    raw_msg: Any, doctor_id: str, patient_id: str
) -> dict[str, Any] | None:
    msg_id = _msg_id(raw_msg)
    msg_type = getattr(raw_msg, "type", None)
    if (msg_type and msg_type not in _ALLOWED_TYPES) or _is_deleted(raw_msg):
        return None
    text = _clean_text(getattr(raw_msg, "text", None))
    if not text:
        return None

    user = getattr(raw_msg, "user", None)
    raw_sender = getattr(user, "id", None) if user is not None else None
    sender_id = str(raw_sender) if raw_sender is not None else None
    role = {patient_id: "PATIENT", doctor_id: "DOCTOR"}.get(sender_id)
    if role is None:
        return None

    created_dt = _required_utc(getattr(raw_msg, "created_at", None), "created_at")
    raw_updated = getattr(raw_msg, "updated_at", None)
    updated_dt = (
        created_dt if raw_updated is None else _required_utc(raw_updated, "updated_at")
    )
    return {
        "id": msg_id,
        "text": text,
        "role": role,
        "sender_id": sender_id,
        "created_at": created_dt,
        "updated_at": updated_dt,
    }


def _sorted_messages(
    raw_by_id: dict[str, Any], doctor_id: str, patient_id: str
) -> list[dict[str, Any]]:
    items = [
        m
        for raw in raw_by_id.values()
        if (m := _normalize_msg(raw, doctor_id, patient_id)) is not None
    ]
    items.sort(key=lambda m: (m["created_at"], m["id"]))
    return items


def read_messages(appointment: Appointment) -> list[dict[str, str]]:
    """Read valid text messages for an appointment from Stream, oldest first."""
    doc_id, pat_id = _participant_ids(appointment)
    raw_by_id = _fetch_raw_messages(appointment)
    return [
        {
            **m,
            "created_at": m["created_at"].isoformat(),
            "updated_at": m["updated_at"].isoformat(),
        }
        for m in _sorted_messages(raw_by_id, doc_id, pat_id)
    ]


def _merge(current: str, detected: str) -> str:
    return detected if _RANK[detected] > _RANK[current] else current


def _needs_redaction(snap: DraftSourceSnapshot, target: str, is_approved: bool) -> bool:
    return (
        not is_approved
        and target == _DELETED
        and (not snap.content_redacted or snap.content_snapshot != "")
    )


def _needs_write(snap: DraftSourceSnapshot, target: str, is_approved: bool) -> bool:
    return target != snap.source_status or _needs_redaction(snap, target, is_approved)


def _reason_status(snap: DraftSourceSnapshot, reason: str | None) -> str:
    if snap.source_status == _DELETED:
        return _DELETED
    current = _clean_text(reason)
    original = _clean_text(snap.content_snapshot)
    if not current and original:
        return _DELETED
    return (
        _merge(snap.source_status, _EDITED)
        if current != original
        else snap.source_status
    )


def _chat_status(
    snap: DraftSourceSnapshot,
    raw_by_id: dict[str, Any],
    doc_id: str,
    pat_id: str,
) -> tuple[str, bool]:
    if snap.source_status == _DELETED:
        return _DELETED, True
    raw_msg = raw_by_id.get(snap.external_source_id)
    if raw_msg is None:
        # Never treat absence without reliable deletion evidence as DELETED.
        return snap.source_status, False
    if _is_deleted(raw_msg):
        return _DELETED, True

    try:
        msg = _normalize_msg(raw_msg, doc_id, pat_id)
    except StreamReadError:
        return snap.source_status, False

    ver_dt = _to_utc(snap.source_version) if snap.source_version else None
    changed = (
        msg is None
        or msg["role"] != snap.speaker_role
        or (
            not snap.content_redacted
            and msg["text"] != _clean_text(snap.content_snapshot)
        )
        or (
            snap.source_timestamp is not None
            and _to_utc(snap.source_timestamp) != msg["created_at"]
        )
        or (
            bool(snap.source_version)
            and (
                ver_dt != msg["updated_at"]
                if ver_dt is not None
                else snap.source_version != msg["updated_at"].isoformat()
            )
        )
    )
    return (
        _merge(snap.source_status, _EDITED) if changed else snap.source_status
    ), True


def _apply_updates(
    draft_id: int,
    appointment_id: int,
    actor: Any,
    chat_detected: dict[int, str],
) -> list[DraftSourceSnapshot]:
    with transaction.atomic():
        locked_appt = Appointment.objects.select_for_update().get(pk=appointment_id)
        locked_draft = (
            ConsultationDraft.objects.select_for_update()
            .select_related("appointment", "origin_request")
            .get(pk=draft_id)
        )
        # Re-read actor from DB without locking User to avoid Appointment/User deadlocks.
        fresh_actor = (
            User.objects.filter(pk=actor.pk).first()
            if getattr(actor, "pk", None) is not None
            else None
        )
        if not can_view_draft(fresh_actor, locked_draft, appointment=locked_appt):
            raise ScribeScopeError("Not authorized to inspect this draft.")

        snaps = list(
            DraftSourceSnapshot.objects.select_for_update()
            .filter(draft=locked_draft)
            .order_by("source_ref")
        )
        is_approved = locked_draft.status == ConsultationDraft.Status.APPROVED
        for snap in snaps:
            target = (
                _reason_status(snap, locked_appt.reason)
                if snap.source_type == DraftSourceSnapshot.SourceType.BOOKING_REASON
                else _merge(
                    snap.source_status, chat_detected.get(snap.pk, snap.source_status)
                )
            )
            if not _needs_write(snap, target, is_approved):
                continue
            snap.source_status = target
            fields = ["source_status", "updated_at"]
            if _needs_redaction(snap, target, is_approved):
                snap.content_snapshot = ""
                snap.content_redacted = True
                fields.extend(["content_snapshot", "content_redacted"])
            snap.save(update_fields=fields)
        return snaps


def inspect_sources(draft: ConsultationDraft, actor: Any) -> dict[str, Any]:
    """Compare a draft's cited sources against DB/Stream without locking over I/O."""
    appointment = draft.appointment
    if not can_view_draft(actor, draft, appointment=appointment):
        raise ScribeScopeError("Not authorized to inspect this draft.")

    snaps = list(DraftSourceSnapshot.objects.filter(draft=draft).order_by("source_ref"))
    cited_ids = {
        s.external_source_id
        for s in snaps
        if s.source_type == DraftSourceSnapshot.SourceType.CHAT_MESSAGE
    }
    # shortcut: origin_request.created_at is a conservative cutoff because the exact
    # Stream read time is not stored; uncited messages sent between request creation
    # and worker read may appear in new_messages.
    cutoff = _to_utc(
        draft.origin_request.created_at
        if draft.origin_request_id is not None and draft.origin_request is not None
        else draft.created_at
    )

    raw_by_id: dict[str, Any] | None = None
    doc_id = pat_id = ""
    unverified = False
    try:
        doc_id, pat_id = _participant_ids(appointment)
        raw_by_id = _fetch_raw_messages(appointment)
    except StreamReadError as exc:
        unverified = True
        logger.warning(
            "Stream source inspection failed (draft_id=%s, appointment_id=%s, retryable=%s)",
            draft.pk,
            appointment.pk,
            exc.retryable,
        )

    is_approved = draft.status == ConsultationDraft.Status.APPROVED
    chat_detected: dict[int, str] = {}
    dirty = False
    for snap in snaps:
        if snap.source_type == DraftSourceSnapshot.SourceType.BOOKING_REASON:
            target = _reason_status(snap, appointment.reason)
            dirty = dirty or _needs_write(snap, target, is_approved)
        elif raw_by_id is None:
            unverified = unverified or (snap.source_status != _DELETED)
        else:
            target, verified = _chat_status(snap, raw_by_id, doc_id, pat_id)
            chat_detected[snap.pk] = target
            unverified = unverified or not verified
            dirty = dirty or _needs_write(snap, target, is_approved)

    if dirty:
        snaps = _apply_updates(draft.pk, appointment.pk, actor, chat_detected)

    new_messages: list[dict[str, str]] = []
    if raw_by_id is not None:
        try:
            for msg in _sorted_messages(raw_by_id, doc_id, pat_id):
                if (
                    msg["id"] not in cited_ids
                    and cutoff is not None
                    and msg["created_at"] > cutoff
                ):
                    new_messages.append(
                        {
                            "text": msg["text"],
                            "role": msg["role"],
                            "created_at": msg["created_at"].isoformat(),
                        }
                    )
        except StreamReadError:
            unverified = True

    sources = [
        {
            "ref": s.source_ref,
            "text": "" if s.content_redacted else s.content_snapshot,
            "role": s.speaker_role,
            "created_at": (
                ts.isoformat()
                if (ts := _to_utc(s.source_timestamp)) is not None
                else None
            ),
            "status": s.source_status,
        }
        for s in snaps
    ]
    if any(s.source_status != _CURRENT for s in snaps):
        freshness = "CHANGED"
    elif unverified:
        freshness = "UNVERIFIED"
    elif new_messages:
        freshness = "NEW_MESSAGES"
    else:
        freshness = "CURRENT"

    return {"sources": sources, "freshness": freshness, "new_messages": new_messages}
