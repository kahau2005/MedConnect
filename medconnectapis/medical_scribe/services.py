import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import PermissionDenied

from medconnectapp.models import Appointment, User
from medconnectapp.services.exceptions import BusinessRuleError, ConflictError

from . import ai, stream
from .ai import GROUPS
from .exceptions import ScribeScopeError
from .models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
    booking_reason_external_id,
)
from .permissions import can_apply_draft, can_dismiss_draft, can_request_draft

logger = logging.getLogger(__name__)

APPLICABLE_GROUPS = tuple(g for g in GROUPS if g != "unanswered_questions")

_TAINTED_SOURCE_STATUSES = (
    DraftSourceSnapshot.SourceStatus.EDITED,
    DraftSourceSnapshot.SourceStatus.DELETED,
)

_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Z0-9_]{1,64}$")


class ScribeNotFoundError(Exception):
    """Raised when the target appointment or draft does not exist."""


class ScribeConflictError(Exception):
    """Raised when a live request owned by another doctor blocks creation."""


class RetryableGenerationError(Exception):
    """Raised when the worker hits a transient Stream or AI failure."""

    def __init__(self, error_code: str):
        super().__init__(error_code)
        self.error_code = error_code[:64]


class _DeadlineExpired(Exception):
    """Internal sentinel used to roll back writes when a deadline passes mid-transaction."""


@dataclass(frozen=True)
class ClaimedGenerationContext:
    request_id: int
    appointment: Appointment
    requested_by_id: int
    force_regenerate: bool
    deadline: datetime


def _safe_error_code(exc: Exception, default: str) -> str:
    raw = getattr(exc, "code", None)
    if isinstance(raw, str):
        normalized = raw.upper()
        if _SAFE_ERROR_CODE_RE.fullmatch(normalized):
            return normalized
    return default


def request_deadline(gen_request: DraftGenerationRequest) -> datetime:
    return gen_request.created_at + timedelta(
        seconds=settings.SCRIBE_REQUEST_TIMEOUT_SECONDS
    )


def _mark_request_failed_locked(
    gen_request: DraftGenerationRequest,
    *,
    error_code: str,
    now: datetime,
) -> bool:
    if gen_request.status not in DraftGenerationRequest.LIVE_STATUSES:
        return False
    gen_request.status = DraftGenerationRequest.Status.FAILED
    gen_request.error_code = error_code[:64]
    gen_request.error_detail = ""
    gen_request.completed_at = now
    gen_request.save(
        update_fields=[
            "status",
            "error_code",
            "error_detail",
            "completed_at",
            "updated_at",
        ]
    )
    return True


def _expire_if_stale_locked(gen_request: DraftGenerationRequest, now: datetime) -> bool:
    if gen_request.status not in DraftGenerationRequest.LIVE_STATUSES:
        return False
    if now < request_deadline(gen_request):
        return False
    return _mark_request_failed_locked(gen_request, error_code="TIMEOUT", now=now)


def expire_request_if_stale(request_id: int) -> bool:
    """Conditionally fail a live request whose server deadline has passed."""
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.SCRIBE_REQUEST_TIMEOUT_SECONDS)
    updated = DraftGenerationRequest.objects.filter(
        pk=request_id,
        status__in=DraftGenerationRequest.LIVE_STATUSES,
        created_at__lte=cutoff,
    ).update(
        status=DraftGenerationRequest.Status.FAILED,
        active_slot=None,
        error_code="TIMEOUT",
        error_detail="",
        completed_at=now,
        updated_at=now,
    )
    return updated > 0


def finalize_request_failure(request_id: int, *, error_code: str) -> bool:
    """Conditionally transition a live request to FAILED without overwriting terminal state."""
    now = timezone.now()
    updated = DraftGenerationRequest.objects.filter(
        pk=request_id,
        status__in=DraftGenerationRequest.LIVE_STATUSES,
    ).update(
        status=DraftGenerationRequest.Status.FAILED,
        active_slot=None,
        error_code=error_code[:64],
        error_detail="",
        completed_at=now,
        updated_at=now,
    )
    if updated:
        logger.info(
            "scribe_request_failed request_id=%s code=%s", request_id, error_code[:64]
        )
    return updated > 0


def _enqueue_generation_task(request_id: int) -> None:
    from .tasks import generate_draft_task

    try:
        generate_draft_task.delay(request_id)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "scribe_enqueue_failed request_id=%s error_type=%s",
            request_id,
            type(exc).__name__,
        )
        finalize_request_failure(request_id, error_code="ENQUEUE_FAILED")


def create_or_get_generation_request(
    user: User,
    appointment_id: int,
    *,
    idempotency_key: str,
    force_regenerate: bool = False,
) -> tuple[DraftGenerationRequest, bool]:
    """Create a queued generation request, replay by idempotency key, or join an active one."""
    # Consistent lock order across all transactions: Appointment -> Request -> Draft.
    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update()
            .filter(pk=appointment_id, active=True)
            .first()
        )
        if appointment is None:
            raise ScribeNotFoundError("Appointment not found.")
        if not can_request_draft(user, appointment):
            raise PermissionDenied(
                "You do not have permission to generate a draft for this appointment."
            )

        existing_by_key = (
            DraftGenerationRequest.objects.select_for_update()
            .filter(appointment=appointment, idempotency_key=idempotency_key)
            .first()
        )
        if existing_by_key is not None:
            if existing_by_key.requested_by_id != user.id:
                raise PermissionDenied(
                    "You do not have permission to access this generation request."
                )
            _expire_if_stale_locked(existing_by_key, timezone.now())
            return existing_by_key, False

        active_req = (
            DraftGenerationRequest.objects.select_for_update()
            .filter(appointment=appointment, active_slot=True)
            .first()
        )
        now = timezone.now()
        if active_req is not None and not _expire_if_stale_locked(active_req, now):
            if active_req.requested_by_id != user.id:
                raise ScribeConflictError(
                    "Another generation request is still running for this appointment."
                )
            return active_req, False

        gen_request = DraftGenerationRequest.objects.create(
            appointment=appointment,
            requested_by=user,
            idempotency_key=idempotency_key,
            force_regenerate=force_regenerate,
            status=DraftGenerationRequest.Status.QUEUED,
        )
        request_id = gen_request.id
        transaction.on_commit(lambda: _enqueue_generation_task(request_id))
        logger.info(
            "scribe_request_queued request_id=%s appointment_id=%s force=%s",
            request_id,
            appointment.id,
            force_regenerate,
        )
        return gen_request, True


def dismiss_draft(user: User, appointment_id: int, draft_id: int) -> None:
    """Conditionally dismiss a READY draft while holding Appointment -> Draft locks."""
    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update()
            .filter(pk=appointment_id, active=True)
            .first()
        )
        if appointment is None:
            raise ScribeNotFoundError("Appointment not found.")

        draft = (
            ConsultationDraft.objects.select_for_update()
            .filter(pk=draft_id, appointment_id=appointment.id)
            .first()
        )
        if draft is None:
            raise ScribeNotFoundError("Draft not found.")
        draft.appointment = appointment
        if not can_dismiss_draft(user, draft, appointment=appointment):
            raise PermissionDenied("You do not have permission to dismiss this draft.")
        draft.status = ConsultationDraft.Status.DISMISSED
        draft.dismissed_at = timezone.now()
        draft.save(update_fields=["status", "dismissed_at", "updated_at"])


def _require_approvable_draft(
    actor: User | None,
    draft: ConsultationDraft | None,
    *,
    appointment: Appointment | None = None,
) -> ConsultationDraft:
    if draft is None or draft.status != ConsultationDraft.Status.READY:
        raise ConflictError(
            "Bản nháp không khả dụng để duyệt.",
            code="draft_unavailable",
        )
    if not can_apply_draft(actor, draft, appointment=appointment):
        raise PermissionDenied("Bạn không có quyền duyệt bản nháp này.")
    return draft


def prepare_draft_approval(
    actor: User,
    appointment: Appointment,
    *,
    draft_id: int,
    selected_item_ids: list[str],
    accept_new_messages: bool = False,
) -> tuple[list[str], list[str]]:
    """Validate draft approval eligibility and recheck all sources outside DB locks."""
    draft = _require_approvable_draft(
        actor,
        ConsultationDraft.objects.select_related("appointment", "origin_request")
        .filter(pk=draft_id, appointment_id=appointment.pk)
        .first(),
        appointment=appointment,
    )

    applicable_ids = [
        item["id"]
        for group in APPLICABLE_GROUPS
        for item in draft.structured_payload.get(group, ())
        if item.get("id")
    ]
    selected_set = set(selected_item_ids)
    if (
        not selected_item_ids
        or len(selected_set) != len(selected_item_ids)
        or not selected_set.issubset(applicable_ids)
    ):
        raise BusinessRuleError(
            "Danh sách mục đã chọn chứa mục không hợp lệ hoặc không thể áp dụng"
        )
    selected = [item_id for item_id in applicable_ids if item_id in selected_set]
    deselected = [item_id for item_id in applicable_ids if item_id not in selected_set]

    try:
        inspection = stream.inspect_sources(draft, actor=actor)
    except ScribeScopeError:
        raise PermissionDenied("Bạn không có quyền duyệt bản nháp này.") from None

    freshness = inspection["freshness"]
    if freshness == "CHANGED":
        raise ConflictError(
            "Nguồn trích dẫn đã bị sửa hoặc xóa. Vui lòng tạo lại bản nháp.",
            code="source_changed",
        )
    if freshness == "UNVERIFIED":
        raise ConflictError(
            "Chưa thể xác minh nguồn trích dẫn. Vui lòng thử lại hoặc lưu thủ công.",
            code="source_unverified",
        )
    if freshness == "NEW_MESSAGES" and not accept_new_messages:
        raise ConflictError(
            "Có tin nhắn mới sau khi tạo bản nháp. Vui lòng xem tin mới hoặc xác nhận tiếp tục lưu.",
            code="new_messages",
        )
    return selected, deselected


def approve_draft_locked(
    *,
    appointment_id: int,
    actor: User,
    draft_id: int,
    selected_item_ids: list[str],
    deselected_item_ids: list[str],
    saved_symptoms: str,
    now: datetime,
) -> None:
    """Lock and approve a READY draft inside the appointment save transaction."""
    locked_draft = _require_approvable_draft(
        User.objects.filter(pk=actor.pk).first(),
        ConsultationDraft.objects.select_for_update()
        .select_related("appointment")
        .filter(pk=draft_id, appointment_id=appointment_id)
        .first(),
    )

    if (
        DraftSourceSnapshot.objects.filter(draft=locked_draft)
        .exclude(source_status=DraftSourceSnapshot.SourceStatus.CURRENT)
        .exists()
    ):
        raise ConflictError(
            "Nguồn trích dẫn đã bị sửa hoặc xóa. Vui lòng tạo lại bản nháp.",
            code="source_changed",
        )

    locked_draft.status = ConsultationDraft.Status.APPROVED
    locked_draft.selected_item_ids = selected_item_ids
    locked_draft.deselected_item_ids = deselected_item_ids
    locked_draft.saved_symptoms_snapshot = saved_symptoms
    locked_draft.approved_at = now
    locked_draft.save(
        update_fields=[
            "status",
            "selected_item_ids",
            "deselected_item_ids",
            "saved_symptoms_snapshot",
            "approved_at",
            "updated_at",
        ]
    )


def claim_request(
    request_id: int, *, is_retry: bool = False
) -> ClaimedGenerationContext | None:
    """Claim a QUEUED request (or re-verify a PROCESSING retry) without holding locks across I/O."""
    appointment_id = (
        DraftGenerationRequest.objects.filter(pk=request_id)
        .values_list("appointment_id", flat=True)
        .first()
    )
    if appointment_id is None:
        return None

    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update().filter(pk=appointment_id).first()
        )
        gen_request = (
            DraftGenerationRequest.objects.select_for_update()
            .filter(pk=request_id)
            .first()
        )
        now = timezone.now()
        if appointment is None or gen_request is None:
            return None
        if gen_request.status in DraftGenerationRequest.TERMINAL_STATUSES:
            return None
        if not is_retry and gen_request.status != DraftGenerationRequest.Status.QUEUED:
            return None
        if is_retry and gen_request.status != DraftGenerationRequest.Status.PROCESSING:
            return None
        if _expire_if_stale_locked(gen_request, now):
            return None

        actor = User.objects.filter(pk=gen_request.requested_by_id).first()
        if not can_request_draft(actor, appointment):
            _mark_request_failed_locked(
                gen_request, error_code="PERMISSION_DENIED", now=now
            )
            return None

        if gen_request.status == DraftGenerationRequest.Status.QUEUED:
            gen_request.status = DraftGenerationRequest.Status.PROCESSING
            gen_request.save(update_fields=["status", "updated_at"])

        return ClaimedGenerationContext(
            request_id=gen_request.id,
            appointment=appointment,
            requested_by_id=gen_request.requested_by_id,
            force_regenerate=gen_request.force_regenerate,
            deadline=request_deadline(gen_request),
        )


def _find_reusable_draft(
    *,
    appointment_id: int,
    doctor_id: int,
    input_hash: str,
    config_hash: str,
) -> ConsultationDraft | None:
    return (
        ConsultationDraft.objects.filter(
            appointment_id=appointment_id,
            created_by_id=doctor_id,
            status=ConsultationDraft.Status.READY,
            input_hash=input_hash,
            config_hash=config_hash,
        )
        .exclude(source_snapshots__source_status__in=_TAINTED_SOURCE_STATUSES)
        .order_by("-version_number", "-id")
        .first()
    )


def _extract_cited_refs(structured_payload: dict) -> set[str]:
    refs: set[str] = set()
    for group_name in GROUPS:
        items = structured_payload.get(group_name)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            sources = item.get("sources")
            if not isinstance(sources, list):
                continue
            for ref in sources:
                if isinstance(ref, str) and ref:
                    refs.add(ref)
    return refs


def _parse_iso_datetime(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if timezone.is_aware(value) else timezone.make_aware(value)
    if isinstance(value, str):
        parsed = parse_datetime(value)
        if parsed is None:
            return None
        return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)
    return None


def _finalize_request(
    claim: ClaimedGenerationContext,
    *,
    input_hash: str,
    config_hash: str,
    reused_draft_id: int | None = None,
    new_draft_kwargs: dict | None = None,
    sources_by_ref: dict[str, dict] | None = None,
    cited_refs: set[str] | None = None,
) -> str:
    """Atomically finalize a PROCESSING request by reusing or creating a draft."""
    reused = reused_draft_id is not None
    try:
        with transaction.atomic():
            appointment = (
                Appointment.objects.select_for_update()
                .filter(pk=claim.appointment.id)
                .first()
            )
            gen_request = (
                DraftGenerationRequest.objects.select_for_update()
                .filter(pk=claim.request_id)
                .first()
            )
            now = timezone.now()
            if (
                appointment is None
                or gen_request is None
                or gen_request.status != DraftGenerationRequest.Status.PROCESSING
                or gen_request.active_slot is not True
            ):
                return "ABORTED"
            if _expire_if_stale_locked(gen_request, now):
                return "ABORTED"

            actor = User.objects.filter(pk=gen_request.requested_by_id).first()
            if not can_request_draft(actor, appointment):
                _mark_request_failed_locked(
                    gen_request, error_code="PERMISSION_DENIED", now=now
                )
                return "ABORTED"

            if reused:
                draft = (
                    ConsultationDraft.objects.select_for_update()
                    .filter(
                        pk=reused_draft_id,
                        appointment=appointment,
                        created_by=actor,
                        status=ConsultationDraft.Status.READY,
                        input_hash=input_hash,
                        config_hash=config_hash,
                    )
                    .first()
                )
                if (
                    draft is None
                    or DraftSourceSnapshot.objects.filter(
                        draft=draft,
                        source_status__in=_TAINTED_SOURCE_STATUSES,
                    ).exists()
                ):
                    return "CACHE_INVALIDATED"
            else:
                max_version = (
                    ConsultationDraft.objects.filter(appointment=appointment).aggregate(
                        max_ver=Max("version_number")
                    )["max_ver"]
                    or 0
                )
                draft = ConsultationDraft.objects.create(
                    appointment=appointment,
                    created_by=actor,
                    origin_request=gen_request,
                    version_number=max_version + 1,
                    status=ConsultationDraft.Status.READY,
                    input_hash=input_hash,
                    config_hash=config_hash,
                    **(new_draft_kwargs or {}),
                )

                sources_map = sources_by_ref or {}
                for ref in sorted(cited_refs or ()):
                    src = sources_map[ref]
                    is_reason = ref == "r1"
                    DraftSourceSnapshot.objects.create(
                        draft=draft,
                        source_ref=ref,
                        source_type=(
                            DraftSourceSnapshot.SourceType.BOOKING_REASON
                            if is_reason
                            else DraftSourceSnapshot.SourceType.CHAT_MESSAGE
                        ),
                        external_source_id=(
                            booking_reason_external_id(appointment.id)
                            if is_reason
                            else str(src["id"])
                        ),
                        speaker_role=src.get("role")
                        or DraftSourceSnapshot.SpeakerRole.PATIENT,
                        source_timestamp=_parse_iso_datetime(src.get("created_at")),
                        source_version=str(src.get("updated_at") or "")[:64],
                        content_snapshot=src.get("text") or "",
                        source_status=DraftSourceSnapshot.SourceStatus.CURRENT,
                        content_redacted=False,
                    )

            finish_now = timezone.now()
            if finish_now >= request_deadline(gen_request):
                raise _DeadlineExpired

            gen_request.status = DraftGenerationRequest.Status.SUCCEEDED
            gen_request.result_draft = draft
            gen_request.reused_existing_draft = reused
            gen_request.completed_at = finish_now
            gen_request.save(
                update_fields=[
                    "status",
                    "result_draft",
                    "reused_existing_draft",
                    "completed_at",
                    "updated_at",
                ]
            )
            logger.info(
                "scribe_request_succeeded request_id=%s draft_id=%s version=%s reused=%s input_tokens=%s output_tokens=%s latency_ms=%s",
                gen_request.id,
                draft.id,
                draft.version_number,
                reused,
                draft.input_tokens,
                draft.output_tokens,
                draft.latency_ms,
            )
            return "OK"
    except _DeadlineExpired:
        finalize_request_failure(claim.request_id, error_code="TIMEOUT")
        return "ABORTED"


def execute_generation_request(request_id: int, *, is_retry: bool = False) -> None:
    """Run one attempt of draft generation without holding DB locks across Stream or AI calls."""
    claim = claim_request(request_id, is_retry=is_retry)
    if claim is None:
        return

    try:
        raw_messages = stream.read_messages(claim.appointment)
    except stream.StreamReadError as exc:
        if exc.retryable and timezone.now() < claim.deadline:
            raise RetryableGenerationError("STREAM_ERROR") from None
        code = "TIMEOUT" if timezone.now() >= claim.deadline else "STREAM_ERROR"
        finalize_request_failure(request_id, error_code=code)
        return

    try:
        sources = ai.normalize(claim.appointment.reason or "", raw_messages)
        if not sources:
            finalize_request_failure(request_id, error_code="EMPTY_SOURCES")
            return
        if claim.appointment.created_at is not None:
            booking_time = claim.appointment.created_at.isoformat()
            sources = [
                {
                    **src,
                    "created_at": src.get("created_at") or booking_time,
                    "updated_at": src.get("updated_at") or booking_time,
                }
                if src.get("ref") == "r1"
                else src
                for src in sources
            ]
        model_name = settings.SCRIBE_MODEL
        input_hash, config_hash = ai.hashes(sources, model_name)
    except ai.ScribeAIError as exc:
        finalize_request_failure(
            request_id, error_code=_safe_error_code(exc, "INVALID_INPUT")
        )
        return

    if not claim.force_regenerate:
        cached_draft = _find_reusable_draft(
            appointment_id=claim.appointment.id,
            doctor_id=claim.requested_by_id,
            input_hash=input_hash,
            config_hash=config_hash,
        )
        if cached_draft is not None:
            outcome = _finalize_request(
                claim,
                input_hash=input_hash,
                config_hash=config_hash,
                reused_draft_id=cached_draft.id,
            )
            if outcome in ("OK", "ABORTED"):
                return

    remaining_ms = int((claim.deadline - timezone.now()).total_seconds() * 1000)
    if remaining_ms <= 0:
        finalize_request_failure(request_id, error_code="TIMEOUT")
        return

    api_key = settings.GEMINI_API_KEY
    if not api_key:
        finalize_request_failure(request_id, error_code="CONFIG_ERROR")
        return

    timeout_ms = min(settings.SCRIBE_AI_TIMEOUT_MS, remaining_ms)
    try:
        ai_result = ai.extract(
            sources,
            model=model_name,
            api_key=api_key,
            timeout_ms=timeout_ms,
        )
    except ai.ScribeAIError as exc:
        error_code = _safe_error_code(exc, "AI_ERROR")
        if exc.retryable and timezone.now() < claim.deadline:
            raise RetryableGenerationError(error_code) from None
        code = "TIMEOUT" if timezone.now() >= claim.deadline else error_code
        finalize_request_failure(request_id, error_code=code)
        return

    structured_payload = ai_result.get("structured_payload")
    if not isinstance(structured_payload, dict):
        finalize_request_failure(request_id, error_code="INVALID_OUTPUT")
        return

    sources_by_ref = {src["ref"]: src for src in sources if "ref" in src}
    cited_refs = _extract_cited_refs(structured_payload)
    if not cited_refs.issubset(sources_by_ref.keys()):
        finalize_request_failure(request_id, error_code="INVALID_SOURCE_REF")
        return
    if not any(
        isinstance(structured_payload.get(group), list) and structured_payload[group]
        for group in GROUPS
    ):
        finalize_request_failure(request_id, error_code="UNRELIABLE_OUTPUT")
        return

    new_draft_kwargs = {
        "model_name": ai_result.get("model_name") or model_name,
        "prompt_version": ai_result.get("prompt_version") or "",
        "schema_version": ai_result.get("schema_version") or "",
        "verifier_mode": "A",
        "input_tokens": ai_result.get("input_tokens"),
        "output_tokens": ai_result.get("output_tokens"),
        "latency_ms": ai_result.get("latency_ms"),
        "validation_drop_counts": ai_result.get("validation_drop_counts") or {},
        "structured_payload": structured_payload,
    }
    _finalize_request(
        claim,
        input_hash=input_hash,
        config_hash=config_hash,
        new_draft_kwargs=new_draft_kwargs,
        sources_by_ref=sources_by_ref,
        cited_refs=cited_refs,
    )
