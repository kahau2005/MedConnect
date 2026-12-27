from django.conf import settings
from django.db import models
from django.db.models import Q

from .exceptions import (
    ScribeImmutabilityError,
    ScribeScopeError,
    ScribeStateTransitionError,
    ScribeValidationError,
)


def booking_reason_external_id(appointment_id: int) -> str:
    return f"appointment:{appointment_id}:reason"


def _check_immutable(obj, previous, fields: tuple[str, ...], label: str) -> None:
    for field in fields:
        if getattr(previous, field) != getattr(obj, field):
            raise ScribeImmutabilityError(f"{label}.{field} is immutable.")


def _validate_transition(
    transitions: dict[str, frozenset[str]],
    current_status: str,
    new_status: str,
    label: str,
) -> str:
    if new_status not in transitions.get(current_status, frozenset()):
        raise ScribeStateTransitionError(
            f"Invalid {label} transition: {current_status} -> {new_status}."
        )
    return new_status


class DraftGenerationRequest(models.Model):
    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        PROCESSING = "PROCESSING", "Processing"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"

    LIVE_STATUSES = frozenset({Status.QUEUED, Status.PROCESSING})
    TERMINAL_STATUSES = frozenset({Status.SUCCEEDED, Status.FAILED})
    IMMUTABLE_IDENTITY_FIELDS = (
        "appointment_id",
        "requested_by_id",
        "idempotency_key",
        "force_regenerate",
    )
    IMMUTABLE_TERMINAL_FIELDS = (
        "result_draft_id",
        "reused_existing_draft",
        "error_code",
        "error_detail",
        "completed_at",
    )

    appointment = models.ForeignKey(
        "medconnectapp.Appointment",
        on_delete=models.PROTECT,
        related_name="scribe_generation_requests",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="scribe_generation_requests",
    )
    idempotency_key = models.CharField(max_length=128)
    force_regenerate = models.BooleanField(default=False)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    # MariaDB sentinel: True while live (QUEUED/PROCESSING), NULL when terminal.
    active_slot = models.BooleanField(null=True, blank=True, default=True)
    result_draft = models.ForeignKey(
        "ConsultationDraft",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="serving_requests",
    )
    reused_existing_draft = models.BooleanField(default=False)
    error_code = models.CharField(max_length=64, blank=True, default="")
    error_detail = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["appointment", "active_slot"],
                name="uniq_scribe_req_live_appt",
            ),
            models.UniqueConstraint(
                fields=["appointment", "idempotency_key"],
                name="uniq_scribe_req_idempotency",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        active_slot=True,
                        active_slot__isnull=False,
                        status__in=["QUEUED", "PROCESSING"],
                    )
                    | Q(active_slot__isnull=True, status__in=["SUCCEEDED", "FAILED"])
                ),
                name="chk_scribe_req_active_slot",
            ),
            models.CheckConstraint(
                condition=~Q(idempotency_key=""),
                name="chk_scribe_req_idem_nonempty",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="SUCCEEDED", result_draft__isnull=False)
                    | (
                        ~Q(status="SUCCEEDED")
                        & Q(result_draft__isnull=True, reused_existing_draft=False)
                    )
                ),
                name="chk_scribe_req_result_state",
            ),
            models.CheckConstraint(
                condition=~Q(force_regenerate=True, reused_existing_draft=True),
                name="chk_scribe_req_no_force_reuse",
            ),
        ]
        indexes = [
            models.Index(
                fields=["appointment", "status", "created_at"],
                name="idx_scribe_req_appt_status",
            ),
            models.Index(
                fields=["requested_by", "created_at"],
                name="idx_scribe_req_actor_created",
            ),
        ]

    @property
    def is_live(self) -> bool:
        return self.status in self.LIVE_STATUSES

    def _validate_invariants(self) -> None:
        if not (self.idempotency_key or "").strip():
            raise ScribeValidationError("idempotency_key must not be blank.")

        is_create = self.pk is None or self._state.adding
        if is_create:
            if (
                self.appointment_id
                and self.requested_by_id
                and self.appointment.doctor_id != self.requested_by_id
            ):
                raise ScribeScopeError(
                    "DraftGenerationRequest.requested_by must be the appointment's assigned doctor."
                )
        else:
            previous = DraftGenerationRequest.objects.get(pk=self.pk)
            _check_immutable(
                self, previous, self.IMMUTABLE_IDENTITY_FIELDS, "DraftGenerationRequest"
            )
            if self.status != previous.status:
                validate_request_transition(previous.status, self.status)
            if previous.status in self.TERMINAL_STATUSES:
                _check_immutable(
                    self,
                    previous,
                    self.IMMUTABLE_TERMINAL_FIELDS,
                    "Terminal DraftGenerationRequest",
                )

        if self.status == self.Status.SUCCEEDED:
            if self.result_draft_id is None:
                raise ScribeValidationError(
                    "SUCCEEDED request must reference a result_draft."
                )
            if self.force_regenerate and self.reused_existing_draft:
                raise ScribeValidationError(
                    "force_regenerate request cannot reuse an existing draft."
                )
        elif self.result_draft_id is not None or self.reused_existing_draft:
            raise ScribeValidationError(
                "Only SUCCEEDED requests may link a result_draft or mark reuse."
            )

        if self.result_draft_id is not None:
            draft = ConsultationDraft.objects.values(
                "appointment_id", "created_by_id", "origin_request_id"
            ).get(pk=self.result_draft_id)
            if draft["appointment_id"] != self.appointment_id:
                raise ScribeScopeError(
                    "result_draft must belong to the same appointment as the request."
                )
            if draft["created_by_id"] != self.requested_by_id:
                raise ScribeScopeError(
                    "result_draft must belong to the same doctor as the request."
                )
            if (
                self.reused_existing_draft
                and self.pk is not None
                and draft["origin_request_id"] == self.pk
            ):
                raise ScribeValidationError(
                    "A request cannot mark its own newly created draft as reused."
                )
            if not self.reused_existing_draft and (
                self.pk is None or draft["origin_request_id"] != self.pk
            ):
                raise ScribeValidationError(
                    "A non-reused result_draft must have this request as its origin_request."
                )

    def save(self, *args, **kwargs):
        self.active_slot = True if self.status in self.LIVE_STATUSES else None
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "status" in update_fields:
            kwargs["update_fields"] = list(set(update_fields) | {"active_slot"})
        self._validate_invariants()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Request #{self.pk} (appt={self.appointment_id}, {self.status})"


class ConsultationDraft(models.Model):
    class Status(models.TextChoices):
        READY = "READY", "Ready"
        APPROVED = "APPROVED", "Approved"
        DISMISSED = "DISMISSED", "Dismissed"

    TERMINAL_STATUSES = frozenset({Status.APPROVED, Status.DISMISSED})
    IMMUTABLE_IDENTITY_FIELDS = (
        "appointment_id",
        "created_by_id",
        "origin_request_id",
        "version_number",
    )
    IMMUTABLE_ORIGINAL_FIELDS = (
        "structured_payload",
        "input_hash",
        "config_hash",
        "model_name",
        "prompt_version",
        "schema_version",
        "verifier_mode",
        "input_tokens",
        "output_tokens",
        "latency_ms",
        "validation_drop_counts",
    )
    IMMUTABLE_TERMINAL_FIELDS = (
        "selected_item_ids",
        "deselected_item_ids",
        "saved_symptoms_snapshot",
        "approved_at",
        "dismissed_at",
    )

    appointment = models.ForeignKey(
        "medconnectapp.Appointment",
        on_delete=models.PROTECT,
        related_name="consultation_drafts",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="consultation_drafts",
    )
    origin_request = models.OneToOneField(
        DraftGenerationRequest,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="created_draft",
    )
    version_number = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.READY,
    )
    input_hash = models.CharField(max_length=64, blank=True, default="")
    config_hash = models.CharField(max_length=64, blank=True, default="")
    model_name = models.CharField(max_length=100, blank=True, default="")
    prompt_version = models.CharField(max_length=64, blank=True, default="")
    schema_version = models.CharField(max_length=64, blank=True, default="")
    verifier_mode = models.CharField(max_length=32, blank=True, default="")
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    validation_drop_counts = models.JSONField(default=dict, blank=True)

    # Sensitive clinical/review content (superuser-only in Admin).
    structured_payload = models.JSONField(default=dict, blank=True)
    selected_item_ids = models.JSONField(default=list, blank=True)
    deselected_item_ids = models.JSONField(default=list, blank=True)
    saved_symptoms_snapshot = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["appointment", "version_number"],
                name="uniq_scribe_draft_appt_ver",
            ),
            models.CheckConstraint(
                condition=Q(version_number__gte=1),
                name="chk_scribe_draft_ver_pos",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["READY", "APPROVED", "DISMISSED"]),
                name="chk_scribe_draft_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    "appointment",
                    "created_by",
                    "status",
                    "input_hash",
                    "config_hash",
                ],
                name="idx_scribe_draft_cache_lookup",
            ),
            models.Index(
                fields=["appointment", "status", "version_number"],
                name="idx_scribe_draft_appt_status",
            ),
        ]

    def _validate_invariants(self) -> None:
        if self.version_number is None or self.version_number < 1:
            raise ScribeValidationError("version_number must be at least 1.")

        is_create = self.pk is None or self._state.adding
        if is_create:
            if self.status != self.Status.READY:
                raise ScribeValidationError(
                    "ConsultationDraft must be created in READY status."
                )
            if (
                self.appointment_id
                and self.created_by_id
                and self.appointment.doctor_id != self.created_by_id
            ):
                raise ScribeScopeError(
                    "ConsultationDraft.created_by must be the appointment's assigned doctor."
                )
            if self.origin_request_id is not None:
                origin = DraftGenerationRequest.objects.values(
                    "appointment_id", "requested_by_id", "status"
                ).get(pk=self.origin_request_id)
                if origin["appointment_id"] != self.appointment_id:
                    raise ScribeScopeError(
                        "ConsultationDraft.origin_request must belong to the same appointment."
                    )
                if origin["requested_by_id"] != self.created_by_id:
                    raise ScribeScopeError(
                        "ConsultationDraft.origin_request must belong to the same doctor."
                    )
                if origin["status"] == DraftGenerationRequest.Status.FAILED:
                    raise ScribeValidationError(
                        "Cannot create ConsultationDraft for a FAILED origin_request."
                    )
        else:
            previous = ConsultationDraft.objects.get(pk=self.pk)
            _check_immutable(
                self, previous, self.IMMUTABLE_IDENTITY_FIELDS, "ConsultationDraft"
            )
            if self.status != previous.status:
                validate_draft_transition(previous.status, self.status)
            _check_immutable(
                self,
                previous,
                self.IMMUTABLE_ORIGINAL_FIELDS,
                "Original ConsultationDraft",
            )
            if previous.status in self.TERMINAL_STATUSES:
                _check_immutable(
                    self,
                    previous,
                    self.IMMUTABLE_TERMINAL_FIELDS,
                    f"{previous.status} ConsultationDraft",
                )

    def save(self, *args, **kwargs):
        self._validate_invariants()
        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"Draft v{self.version_number} (appt={self.appointment_id}, {self.status})"
        )


class DraftSourceSnapshot(models.Model):
    class SourceType(models.TextChoices):
        BOOKING_REASON = "BOOKING_REASON", "Booking Reason"
        CHAT_MESSAGE = "CHAT_MESSAGE", "Chat Message"

    class SpeakerRole(models.TextChoices):
        PATIENT = "PATIENT", "Patient"
        DOCTOR = "DOCTOR", "Doctor"

    class SourceStatus(models.TextChoices):
        CURRENT = "CURRENT", "Current"
        EDITED = "EDITED", "Edited"
        DELETED = "DELETED", "Deleted"

    IMMUTABLE_FIELDS = (
        "draft_id",
        "source_ref",
        "source_type",
        "external_source_id",
        "speaker_role",
        "source_timestamp",
        "source_version",
    )

    draft = models.ForeignKey(
        ConsultationDraft,
        on_delete=models.PROTECT,
        related_name="source_snapshots",
    )
    source_ref = models.CharField(max_length=32)
    source_type = models.CharField(max_length=32, choices=SourceType.choices)
    external_source_id = models.CharField(max_length=128)
    speaker_role = models.CharField(max_length=20, choices=SpeakerRole.choices)
    source_timestamp = models.DateTimeField(null=True, blank=True)
    source_version = models.CharField(max_length=64, blank=True, default="")
    # Sensitive clinical text (superuser-only in Admin).
    content_snapshot = models.TextField(blank=True, default="")
    source_status = models.CharField(
        max_length=20,
        choices=SourceStatus.choices,
        default=SourceStatus.CURRENT,
    )
    content_redacted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["draft_id", "source_ref"]
        constraints = [
            models.UniqueConstraint(
                fields=["draft", "source_ref"],
                name="uniq_scribe_src_draft_ref",
            ),
            models.UniqueConstraint(
                fields=["draft", "source_type", "external_source_id"],
                name="uniq_scribe_src_draft_ext",
            ),
            models.CheckConstraint(
                condition=~Q(source_ref=""),
                name="chk_scribe_src_ref_nonempty",
            ),
            models.CheckConstraint(
                condition=~Q(external_source_id=""),
                name="chk_scribe_src_ext_nonempty",
            ),
            models.CheckConstraint(
                condition=(
                    Q(content_redacted=False)
                    | Q(source_status="DELETED", content_snapshot="")
                ),
                name="chk_scribe_src_redacted",
            ),
        ]
        indexes = [
            models.Index(
                fields=["source_type", "external_source_id"],
                name="idx_scribe_src_type_ext",
            ),
        ]

    def _check_unapproved_deleted(self) -> None:
        if not self.content_redacted or self.content_snapshot != "":
            raise ScribeValidationError(
                "DELETED source snapshot on an unapproved draft must clear content_snapshot and set content_redacted."
            )

    def _validate_invariants(self) -> str | None:
        if not (self.source_ref or "").strip():
            raise ScribeValidationError("source_ref must not be blank.")
        if not (self.external_source_id or "").strip():
            raise ScribeValidationError("external_source_id must not be blank.")
        if self.content_redacted and (
            self.source_status != self.SourceStatus.DELETED
            or self.content_snapshot != ""
        ):
            raise ScribeValidationError(
                "Redacted source snapshot must have DELETED status and empty content_snapshot."
            )

        is_create = self.pk is None or self._state.adding
        if is_create:
            parent_status = (
                ConsultationDraft.objects.values_list("status", flat=True).get(
                    pk=self.draft_id
                )
                if self.draft_id
                else None
            )
            if (
                parent_status == ConsultationDraft.Status.APPROVED
                and self.content_redacted
            ):
                raise ScribeValidationError(
                    "Cannot create a redacted source snapshot on an APPROVED draft."
                )
            if (
                parent_status != ConsultationDraft.Status.APPROVED
                and self.source_status == self.SourceStatus.DELETED
            ):
                self._check_unapproved_deleted()
            return parent_status

        previous = DraftSourceSnapshot.objects.select_related("draft").get(pk=self.pk)
        _check_immutable(self, previous, self.IMMUTABLE_FIELDS, "DraftSourceSnapshot")
        if self.source_status != previous.source_status:
            validate_source_status_transition(
                previous.source_status, self.source_status
            )
        if previous.content_redacted and (
            not self.content_redacted or self.content_snapshot != ""
        ):
            raise ScribeImmutabilityError(
                "Redacted source snapshot cannot be unredacted or rewritten."
            )

        parent_status = previous.draft.status
        if parent_status == ConsultationDraft.Status.APPROVED:
            if (
                self.content_snapshot != previous.content_snapshot
                or self.content_redacted
            ):
                raise ScribeImmutabilityError(
                    "Source snapshot content on an APPROVED draft must remain preserved."
                )
        elif self.source_status == self.SourceStatus.DELETED:
            self._check_unapproved_deleted()
        elif self.content_snapshot != previous.content_snapshot:
            raise ScribeImmutabilityError(
                "DraftSourceSnapshot.content_snapshot cannot be rewritten; "
                "only ADR-0006 deletion redaction is permitted on unapproved drafts."
            )
        return parent_status

    def save(self, *args, **kwargs):
        parent_status = self._validate_invariants()
        update_fields = kwargs.get("update_fields")
        if (
            update_fields is not None
            and parent_status != ConsultationDraft.Status.APPROVED
            and self.source_status == self.SourceStatus.DELETED
        ):
            kwargs["update_fields"] = list(
                set(update_fields)
                | {"source_status", "content_snapshot", "content_redacted"}
            )
        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"Snapshot {self.source_ref} (draft={self.draft_id}, {self.source_status})"
        )


REQUEST_TRANSITIONS: dict[str, frozenset[str]] = {
    DraftGenerationRequest.Status.QUEUED: frozenset(
        {
            DraftGenerationRequest.Status.PROCESSING,
            DraftGenerationRequest.Status.FAILED,
        }
    ),
    DraftGenerationRequest.Status.PROCESSING: frozenset(
        {
            DraftGenerationRequest.Status.SUCCEEDED,
            DraftGenerationRequest.Status.FAILED,
        }
    ),
    DraftGenerationRequest.Status.SUCCEEDED: frozenset(),
    DraftGenerationRequest.Status.FAILED: frozenset(),
}

DRAFT_TRANSITIONS: dict[str, frozenset[str]] = {
    ConsultationDraft.Status.READY: frozenset(
        {
            ConsultationDraft.Status.APPROVED,
            ConsultationDraft.Status.DISMISSED,
        }
    ),
    ConsultationDraft.Status.APPROVED: frozenset(),
    ConsultationDraft.Status.DISMISSED: frozenset(),
}

SOURCE_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    DraftSourceSnapshot.SourceStatus.CURRENT: frozenset(
        {
            DraftSourceSnapshot.SourceStatus.EDITED,
            DraftSourceSnapshot.SourceStatus.DELETED,
        }
    ),
    DraftSourceSnapshot.SourceStatus.EDITED: frozenset(
        {
            DraftSourceSnapshot.SourceStatus.DELETED,
        }
    ),
    DraftSourceSnapshot.SourceStatus.DELETED: frozenset(),
}


def validate_request_transition(current_status: str, new_status: str) -> str:
    return _validate_transition(
        REQUEST_TRANSITIONS, current_status, new_status, "DraftGenerationRequest"
    )


def validate_draft_transition(current_status: str, new_status: str) -> str:
    return _validate_transition(
        DRAFT_TRANSITIONS, current_status, new_status, "ConsultationDraft"
    )


def validate_source_status_transition(current_status: str, new_status: str) -> str:
    return _validate_transition(
        SOURCE_STATUS_TRANSITIONS, current_status, new_status, "DraftSourceSnapshot"
    )
