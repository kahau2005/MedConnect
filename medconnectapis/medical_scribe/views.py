from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from medconnectapp.models import Appointment, User

from . import services, stream
from .exceptions import ScribeScopeError
from .models import ConsultationDraft, DraftGenerationRequest, DraftSourceSnapshot
from .permissions import (
    CanMutateScribeDraft,
    CanRequestScribeDraft,
    CanViewScribeObject,
    can_view_request,
)

MAX_IDEMPOTENCY_KEY_LENGTH = 128


class NoteDraftCreateSerializer(serializers.Serializer):
    force_regenerate = serializers.BooleanField(required=False, default=False)


def _extract_idempotency_key(request) -> str:
    raw = request.headers.get("Idempotency-Key")
    if raw is None or not raw.strip():
        raise ValidationError({"Idempotency-Key": "This header is required."})
    key = raw.strip()
    if len(key) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValidationError(
            {
                "Idempotency-Key": f"Must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} characters."
            }
        )
    return key


def _serialize_request(gen_request: DraftGenerationRequest) -> dict:
    return {
        "request_id": gen_request.id,
        "status": gen_request.status,
        "error_code": gen_request.error_code,
    }


class NoteDraftCreateView(APIView):
    permission_classes = [CanRequestScribeDraft]
    throttle_scope = "scribe_generate"

    def post(self, request, appointment_id: int):
        appointment = get_object_or_404(
            Appointment.objects.select_related("doctor__user"),
            pk=appointment_id,
            active=True,
        )
        self.check_object_permissions(request, appointment)

        idempotency_key = _extract_idempotency_key(request)
        serializer = NoteDraftCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            gen_request, _ = services.create_or_get_generation_request(
                request.user,
                appointment.id,
                idempotency_key=idempotency_key,
                force_regenerate=serializer.validated_data["force_regenerate"],
            )
        except services.ScribeNotFoundError:
            return Response(status=status.HTTP_404_NOT_FOUND)
        except services.ScribeConflictError:
            return Response(
                {"error_code": "GENERATION_IN_PROGRESS"},
                status=status.HTTP_409_CONFLICT,
            )

        http_status = (
            status.HTTP_202_ACCEPTED if gen_request.is_live else status.HTTP_200_OK
        )
        return Response(_serialize_request(gen_request), status=http_status)


class NoteDraftRequestDetailView(APIView):
    permission_classes = [CanViewScribeObject]
    throttle_scope = "scribe_read"

    def get(self, request, appointment_id: int, request_id: int):
        appointment = get_object_or_404(
            Appointment,
            pk=appointment_id,
            active=True,
        )
        gen_request = get_object_or_404(
            DraftGenerationRequest.objects.select_related(
                "appointment__doctor__user",
                "result_draft",
            ),
            pk=request_id,
            appointment_id=appointment.id,
        )
        self.check_object_permissions(request, gen_request)

        if gen_request.is_live and services.expire_request_if_stale(gen_request.id):
            gen_request.refresh_from_db()

        data = _serialize_request(gen_request)
        if (
            gen_request.status == DraftGenerationRequest.Status.SUCCEEDED
            and gen_request.result_draft_id is not None
        ):
            try:
                inspection = stream.inspect_sources(
                    gen_request.result_draft, actor=request.user
                )
            except ScribeScopeError:
                raise PermissionDenied(
                    "You do not have permission to view this draft."
                ) from None

            fresh_actor = User.objects.filter(pk=request.user.pk).first()
            fresh_request = (
                DraftGenerationRequest.objects.select_related(
                    "appointment__doctor__user",
                    "result_draft",
                )
                .filter(pk=gen_request.id, appointment_id=appointment.id)
                .first()
            )
            if fresh_request is None or not can_view_request(
                fresh_actor, fresh_request, appointment=appointment
            ):
                raise PermissionDenied("You do not have permission to view this draft.")
            data = _serialize_request(fresh_request)
            if (
                fresh_request.status == DraftGenerationRequest.Status.SUCCEEDED
                and fresh_request.result_draft_id is not None
            ):
                fresh_draft = fresh_request.result_draft
                redacted_refs = set(
                    DraftSourceSnapshot.objects.filter(
                        draft_id=fresh_draft.id,
                        content_redacted=True,
                    ).values_list("source_ref", flat=True)
                )
                sources = [
                    {
                        **item,
                        "text": "",
                        "status": DraftSourceSnapshot.SourceStatus.DELETED,
                    }
                    if item.get("ref") in redacted_refs
                    else item
                    for item in inspection["sources"]
                ]
                data["draft"] = {
                    "id": fresh_draft.id,
                    "version_number": fresh_draft.version_number,
                    "status": fresh_draft.status,
                    "structured_payload": fresh_draft.structured_payload,
                    "sources": sources,
                    "freshness": inspection["freshness"],
                    "new_messages": inspection["new_messages"],
                }
        return Response(data, status=status.HTTP_200_OK)


class NoteDraftDismissView(APIView):
    permission_classes = [CanMutateScribeDraft]
    throttle_scope = "scribe_dismiss"

    def post(self, request, appointment_id: int, draft_id: int):
        appointment = get_object_or_404(
            Appointment,
            pk=appointment_id,
            active=True,
        )
        draft = get_object_or_404(
            ConsultationDraft.objects.select_related("appointment__doctor__user"),
            pk=draft_id,
            appointment_id=appointment.id,
        )
        self.check_object_permissions(request, draft)

        try:
            services.dismiss_draft(request.user, appointment.id, draft.id)
        except services.ScribeNotFoundError:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)
