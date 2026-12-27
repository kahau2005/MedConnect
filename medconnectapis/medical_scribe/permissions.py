from rest_framework import permissions

from medconnectapp.models import Appointment, User

from .models import ConsultationDraft, DraftGenerationRequest


def _is_active_doctor(user) -> bool:
    return bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and not getattr(user, "is_superuser", False)
        and getattr(user, "role", None) == User.UserRole.DOCTOR
    )


def _is_assigned_doctor(user, appointment: Appointment | None) -> bool:
    if not _is_active_doctor(user) or appointment is None or not appointment.active:
        return False
    return appointment.doctor_id == user.id


def can_request_draft(user, appointment: Appointment | None) -> bool:
    """Only the assigned doctor may request a draft while the appointment is PENDING."""
    return (
        _is_assigned_doctor(user, appointment)
        and appointment.status == Appointment.AppointmentStatus.PENDING
    )


def can_view_draft(
    user,
    draft: ConsultationDraft | None,
    *,
    appointment: Appointment | None = None,
) -> bool:
    """Assigned doctor who created the draft may view it while PENDING, or only APPROVED once COMPLETED."""
    if draft is None or (
        appointment is not None and draft.appointment_id != appointment.id
    ):
        return False
    if (
        not _is_assigned_doctor(user, draft.appointment)
        or draft.created_by_id != user.id
    ):
        return False
    status = draft.appointment.status
    if status == Appointment.AppointmentStatus.PENDING:
        return True
    return (
        status == Appointment.AppointmentStatus.COMPLETED
        and draft.status == ConsultationDraft.Status.APPROVED
    )


def can_view_request(
    user,
    gen_request: DraftGenerationRequest | None,
    *,
    appointment: Appointment | None = None,
) -> bool:
    """Assigned doctor who created the request may view it while PENDING, or only APPROVED result once COMPLETED."""
    if gen_request is None or (
        appointment is not None and gen_request.appointment_id != appointment.id
    ):
        return False
    if (
        not _is_assigned_doctor(user, gen_request.appointment)
        or gen_request.requested_by_id != user.id
    ):
        return False
    status = gen_request.appointment.status
    if status == Appointment.AppointmentStatus.PENDING:
        return True
    return (
        status == Appointment.AppointmentStatus.COMPLETED
        and gen_request.result_draft_id is not None
        and gen_request.result_draft.status == ConsultationDraft.Status.APPROVED
    )


def can_apply_draft(
    user,
    draft: ConsultationDraft | None,
    *,
    appointment: Appointment | None = None,
) -> bool:
    """Assigned doctor who created a READY draft may apply/approve it while appointment is PENDING."""
    if draft is None or (
        appointment is not None and draft.appointment_id != appointment.id
    ):
        return False
    return (
        _is_assigned_doctor(user, draft.appointment)
        and draft.created_by_id == user.id
        and draft.appointment.status == Appointment.AppointmentStatus.PENDING
        and draft.status == ConsultationDraft.Status.READY
    )


can_dismiss_draft = can_apply_draft


class CanRequestScribeDraft(permissions.BasePermission):
    def has_permission(self, request, view):
        return _is_active_doctor(request.user)

    def has_object_permission(self, request, view, obj):
        if isinstance(obj, Appointment):
            appointment = obj
        elif isinstance(obj, (ConsultationDraft, DraftGenerationRequest)):
            appointment = obj.appointment
        else:
            return False
        return can_request_draft(request.user, appointment)


class CanViewScribeObject(permissions.BasePermission):
    def has_permission(self, request, view):
        return _is_active_doctor(request.user)

    def has_object_permission(self, request, view, obj):
        if isinstance(obj, ConsultationDraft):
            return can_view_draft(request.user, obj)
        if isinstance(obj, DraftGenerationRequest):
            return can_view_request(request.user, obj)
        return False


class CanMutateScribeDraft(permissions.BasePermission):
    def has_permission(self, request, view):
        return _is_active_doctor(request.user)

    def has_object_permission(self, request, view, obj):
        if isinstance(obj, ConsultationDraft):
            return can_apply_draft(request.user, obj)
        return False
