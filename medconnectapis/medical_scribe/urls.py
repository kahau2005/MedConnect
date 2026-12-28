from django.urls import path

from . import views

app_name = "medical_scribe"

urlpatterns = [
    path(
        "note-drafts/",
        views.NoteDraftCreateView.as_view(),
        name="note-draft-create",
    ),
    path(
        "note-draft-requests/<int:request_id>/",
        views.NoteDraftRequestDetailView.as_view(),
        name="note-draft-request-detail",
    ),
    path(
        "note-drafts/<int:draft_id>/dismiss/",
        views.NoteDraftDismissView.as_view(),
        name="note-draft-dismiss",
    ),
]
