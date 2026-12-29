from django.contrib import admin

from medconnectapp.admin import admin_site

from .models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
)

_SAFE_LOOKUP_SUFFIXES = frozenset(
    {"exact", "isnull", "gte", "lte", "gt", "lt", "year", "month", "day"}
)


class ReadOnlyScribeAdmin(admin.ModelAdmin):
    """Strictly read-only ModelAdmin for all Medical Scribe models, even for superusers."""

    SAFE_METADATA_FIELDS: tuple[str, ...] = ()
    SENSITIVE_AUDIT_FIELDS: tuple[str, ...] = ()
    STAFF_ALLOWED_LOOKUP_ROOTS: tuple[str, ...] = ()

    def _is_superuser(self, request) -> bool:
        return bool(
            request is not None and request.user.is_active and request.user.is_superuser
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request, action_location=None):
        return {}

    def get_fields(self, request, obj=None):
        if self.SAFE_METADATA_FIELDS or self.SENSITIVE_AUDIT_FIELDS:
            if self._is_superuser(request):
                return self.SAFE_METADATA_FIELDS + self.SENSITIVE_AUDIT_FIELDS
            return self.SAFE_METADATA_FIELDS
        return super().get_fields(request, obj)

    def get_exclude(self, request, obj=None):
        if self.SENSITIVE_AUDIT_FIELDS and not self._is_superuser(request):
            return self.SENSITIVE_AUDIT_FIELDS
        return ()

    def get_readonly_fields(self, request, obj=None):
        return tuple(self.get_fields(request, obj))

    def lookup_allowed(self, lookup, value, request=None):
        if request is None:
            return False
        if self._is_superuser(request):
            return super().lookup_allowed(lookup, value, request=request)
        parts = lookup.split("__")
        if parts[0] not in self.STAFF_ALLOWED_LOOKUP_ROOTS:
            return False
        if len(parts) > 1 and any(
            part not in _SAFE_LOOKUP_SUFFIXES for part in parts[1:]
        ):
            return False
        return super().lookup_allowed(lookup, value, request=request)


class DraftGenerationRequestAdmin(ReadOnlyScribeAdmin):
    SAFE_METADATA_FIELDS = (
        "id",
        "appointment",
        "requested_by",
        "force_regenerate",
        "status",
        "active_slot",
        "result_draft",
        "reused_existing_draft",
        "error_code",
        "created_at",
        "updated_at",
        "completed_at",
    )
    SENSITIVE_AUDIT_FIELDS = (
        "idempotency_key",
        "error_detail",
    )
    STAFF_ALLOWED_LOOKUP_ROOTS = (
        "status",
        "force_regenerate",
        "reused_existing_draft",
        "error_code",
        "created_at",
    )
    search_fields = ("id", "appointment__id", "error_code")
    list_display = (
        "id",
        "appointment",
        "requested_by",
        "status",
        "force_regenerate",
        "reused_existing_draft",
        "error_code",
        "created_at",
    )
    list_filter = ("status", "force_regenerate", "reused_existing_draft", "error_code")
    ordering = ("-created_at", "-id")


class ConsultationDraftAdmin(ReadOnlyScribeAdmin):
    SAFE_METADATA_FIELDS = (
        "id",
        "appointment",
        "created_by",
        "origin_request",
        "version_number",
        "status",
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
        "created_at",
        "updated_at",
        "approved_at",
        "dismissed_at",
    )
    SENSITIVE_AUDIT_FIELDS = (
        "structured_payload",
        "selected_item_ids",
        "deselected_item_ids",
        "saved_symptoms_snapshot",
    )
    STAFF_ALLOWED_LOOKUP_ROOTS = (
        "status",
        "model_name",
        "verifier_mode",
        "created_at",
    )
    search_fields = (
        "id",
        "appointment__id",
        "input_hash",
        "config_hash",
        "model_name",
    )
    list_display = (
        "id",
        "appointment",
        "created_by",
        "version_number",
        "status",
        "model_name",
        "created_at",
    )
    list_filter = ("status", "model_name", "verifier_mode")
    ordering = ("-created_at", "-id")


class DraftSourceSnapshotAdmin(ReadOnlyScribeAdmin):
    """Superuser-only read-only view for cited source snapshots."""

    def has_module_permission(self, request):
        return self._is_superuser(request)

    def has_view_permission(self, request, obj=None):
        return self._is_superuser(request)

    list_display = (
        "id",
        "draft",
        "source_ref",
        "source_type",
        "speaker_role",
        "source_status",
        "content_redacted",
        "created_at",
    )
    list_filter = ("source_type", "speaker_role", "source_status", "content_redacted")
    search_fields = ("id", "draft__id", "source_ref", "external_source_id")
    ordering = ("-created_at", "-id")
    fields = (
        "id",
        "draft",
        "source_ref",
        "source_type",
        "external_source_id",
        "speaker_role",
        "source_timestamp",
        "source_version",
        "source_status",
        "content_redacted",
        "content_snapshot",
        "created_at",
        "updated_at",
    )


admin_site.register(DraftGenerationRequest, DraftGenerationRequestAdmin)
admin_site.register(ConsultationDraft, ConsultationDraftAdmin)
admin_site.register(DraftSourceSnapshot, DraftSourceSnapshotAdmin)
