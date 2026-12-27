from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from medconnectapp.admin import admin_site
from medconnectapp.models import Appointment, Specialty, User
from medconnectapp.tests.helpers import (
    DUMMY_CACHES,
    TEST_STORAGES,
    create_appointment,
    create_doctor,
    create_user,
    ensure_default_lookup_rows,
)
from medical_scribe.admin import (
    ConsultationDraftAdmin,
    DraftGenerationRequestAdmin,
    DraftSourceSnapshotAdmin,
)
from medical_scribe.models import (
    ConsultationDraft,
    DraftGenerationRequest,
    DraftSourceSnapshot,
)


@override_settings(CACHES=DUMMY_CACHES, STORAGES=TEST_STORAGES)
class ScribeAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_default_lookup_rows()
        cls.specialty = Specialty.objects.create(name="Nội tổng quát")
        cls.doctor = create_doctor(
            username="scribe_adm_doc", specialty=cls.specialty, phone="0974000001"
        )
        cls.patient = create_user(
            username="scribe_adm_pat", phone="0974000002", with_patient_profile=True
        )
        cls.superuser = create_user(
            username="scribe_adm_su",
            role=User.UserRole.ADMIN,
            phone="0974000003",
            is_superuser=True,
        )
        cls.staff_monitor = create_user(
            username="scribe_adm_staff",
            role=User.UserRole.ADMIN,
            phone="0974000004",
        )
        cls.staff_no_perm = create_user(
            username="scribe_adm_noperm",
            role=User.UserRole.ADMIN,
            phone="0974000005",
        )
        User.objects.filter(pk__in=[cls.staff_monitor.pk, cls.staff_no_perm.pk]).update(
            is_staff=True
        )
        cls.staff_monitor.refresh_from_db()
        cls.staff_no_perm.refresh_from_db()

        for model_cls in (
            DraftGenerationRequest,
            ConsultationDraft,
            DraftSourceSnapshot,
        ):
            ct = ContentType.objects.get_for_model(model_cls)
            perm = Permission.objects.get(
                content_type=ct, codename=f"view_{model_cls._meta.model_name}"
            )
            cls.staff_monitor.user_permissions.add(perm)

    def setUp(self):
        self.factory = RequestFactory()
        self.appt = create_appointment(
            patient=self.patient,
            doctor=self.doctor,
            status=Appointment.AppointmentStatus.PENDING,
            reason="SECRET_BOOKING_REASON",
        )
        self.failed_req = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor.user,
            idempotency_key="SECRET_IDEM_KEY_FAILED",
            status=DraftGenerationRequest.Status.FAILED,
            error_code="PROVIDER_ERROR",
            error_detail="SENSITIVE_ERROR_DETAIL_TRACE",
            completed_at=timezone.now(),
        )

        self.gen_request = DraftGenerationRequest.objects.create(
            appointment=self.appt,
            requested_by=self.doctor.user,
            idempotency_key="SECRET_IDEM_KEY_OK",
            status=DraftGenerationRequest.Status.PROCESSING,
        )
        self.draft = ConsultationDraft.objects.create(
            appointment=self.appt,
            created_by=self.doctor.user,
            origin_request=self.gen_request,
            version_number=1,
            input_hash="safe_input_hash_123",
            config_hash="safe_config_hash_456",
            model_name="gemini-2.5-flash",
            prompt_version="p-v1",
            schema_version="s-v1",
            verifier_mode="A",
            structured_payload={
                "findings": [
                    {
                        "id": "item_secret_1",
                        "symptom": "SENSITIVE_PAYLOAD_TEXT",
                        "sources": ["m1"],
                    },
                    {
                        "id": "item_deselected_2",
                        "symptom": "SENSITIVE_DESELECTED_TEXT",
                        "sources": ["m1"],
                    },
                ]
            },
        )
        self.gen_request.status = DraftGenerationRequest.Status.SUCCEEDED
        self.gen_request.result_draft = self.draft
        self.gen_request.completed_at = timezone.now()
        self.gen_request.save()

        self.snapshot = DraftSourceSnapshot.objects.create(
            draft=self.draft,
            source_ref="m1",
            source_type=DraftSourceSnapshot.SourceType.CHAT_MESSAGE,
            external_source_id="stream-secret-1",
            speaker_role=DraftSourceSnapshot.SpeakerRole.PATIENT,
            content_snapshot="SENSITIVE_CHAT_SNAPSHOT_TEXT",
        )

        self.draft.status = ConsultationDraft.Status.APPROVED
        self.draft.selected_item_ids = ["item_secret_1"]
        self.draft.deselected_item_ids = ["item_deselected_2"]
        self.draft.saved_symptoms_snapshot = "SENSITIVE_DOCTOR_SAVED_NOTE"
        self.draft.approved_at = timezone.now()
        self.draft.save()

    def test_scribe_models_registered_on_custom_admin_site_and_strictly_read_only(self):
        for model_cls in (
            DraftGenerationRequest,
            ConsultationDraft,
            DraftSourceSnapshot,
        ):
            self.assertIn(model_cls, admin_site._registry)
            model_admin = admin_site._registry[model_cls]

            for user in (self.staff_monitor, self.superuser):
                req = self.factory.get("/admin/")
                req.user = user
                self.assertFalse(model_admin.has_add_permission(req))
                self.assertFalse(model_admin.has_change_permission(req))
                self.assertFalse(model_admin.has_delete_permission(req))
                self.assertEqual(model_admin.get_actions(req), {})

    def test_staff_without_view_permissions_is_denied(self):
        self.client.force_login(self.staff_no_perm)
        for model_name, obj in (
            ("draftgenerationrequest", self.failed_req),
            ("consultationdraft", self.draft),
            ("draftsourcesnapshot", self.snapshot),
        ):
            self.assertEqual(
                self.client.get(
                    reverse(f"admin:medical_scribe_{model_name}_changelist")
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(
                    reverse(f"admin:medical_scribe_{model_name}_change", args=[obj.pk])
                ).status_code,
                403,
            )

    def test_staff_monitor_sees_only_safe_metadata_and_cannot_search_hidden_content(
        self,
    ):
        staff_req = self.factory.get("/admin/")
        staff_req.user = self.staff_monitor

        for model_cls, admin_cls in (
            (DraftGenerationRequest, DraftGenerationRequestAdmin),
            (ConsultationDraft, ConsultationDraftAdmin),
        ):
            model_admin = admin_site._registry[model_cls]
            self.assertIsInstance(model_admin, admin_cls)
            staff_fields = set(model_admin.get_fields(staff_req))
            for hidden in admin_cls.SENSITIVE_AUDIT_FIELDS:
                self.assertNotIn(hidden, staff_fields)

        snapshot_admin = admin_site._registry[DraftSourceSnapshot]
        self.assertIsInstance(snapshot_admin, DraftSourceSnapshotAdmin)
        self.assertFalse(snapshot_admin.has_view_permission(staff_req))
        self.assertFalse(snapshot_admin.has_module_permission(staff_req))

        self.client.force_login(self.staff_monitor)

        res_req = self.client.get(
            reverse(
                "admin:medical_scribe_draftgenerationrequest_change",
                args=[self.failed_req.pk],
            )
        )
        self.assertEqual(res_req.status_code, 200)
        req_body = res_req.content.decode("utf-8")
        self.assertIn("PROVIDER_ERROR", req_body)
        self.assertNotIn("SECRET_IDEM_KEY_FAILED", req_body)
        self.assertNotIn("SENSITIVE_ERROR_DETAIL_TRACE", req_body)

        res_draft = self.client.get(
            reverse(
                "admin:medical_scribe_consultationdraft_change", args=[self.draft.pk]
            )
        )
        self.assertEqual(res_draft.status_code, 200)
        body = res_draft.content.decode("utf-8")
        self.assertIn("safe_input_hash_123", body)
        self.assertIn("gemini-2.5-flash", body)
        self.assertNotIn("SENSITIVE_PAYLOAD_TEXT", body)
        self.assertNotIn("item_secret_1", body)
        self.assertNotIn("item_deselected_2", body)
        self.assertNotIn("SENSITIVE_DOCTOR_SAVED_NOTE", body)

        # Staff search cannot match hidden sensitive fields.
        req_list_url = reverse("admin:medical_scribe_draftgenerationrequest_changelist")
        for term in ("SECRET_IDEM_KEY_FAILED", "SENSITIVE_ERROR_DETAIL_TRACE"):
            res = self.client.get(req_list_url, {"q": term})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.context["cl"].result_count, 0)

        draft_list_url = reverse("admin:medical_scribe_consultationdraft_changelist")
        for term in (
            "SENSITIVE_PAYLOAD_TEXT",
            "SENSITIVE_DOCTOR_SAVED_NOTE",
            "SECRET_BOOKING_REASON",
        ):
            res = self.client.get(draft_list_url, {"q": term})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.context["cl"].result_count, 0)

        self.assertEqual(
            self.client.get(
                reverse("admin:medical_scribe_draftsourcesnapshot_changelist")
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "admin:medical_scribe_draftsourcesnapshot_change",
                    args=[self.snapshot.pk],
                )
            ).status_code,
            403,
        )

    def test_staff_changelist_lookup_allowed_blocks_sensitive_and_related_traversals(
        self,
    ):
        staff_req = self.factory.get("/admin/")
        staff_req.user = self.staff_monitor
        su_req = self.factory.get("/admin/")
        su_req.user = self.superuser

        draft_admin = admin_site._registry[ConsultationDraft]
        req_admin = admin_site._registry[DraftGenerationRequest]

        self.assertTrue(
            draft_admin.lookup_allowed("status__exact", "APPROVED", request=staff_req)
        )
        self.assertTrue(
            req_admin.lookup_allowed("status__exact", "SUCCEEDED", request=staff_req)
        )

        blocked_lookups = [
            (draft_admin, "structured_payload__icontains"),
            (draft_admin, "saved_symptoms_snapshot__icontains"),
            (draft_admin, "source_snapshots__content_snapshot__icontains"),
            (draft_admin, "appointment__reason__icontains"),
            (draft_admin, "appointment__symptoms__icontains"),
            (req_admin, "idempotency_key__icontains"),
            (req_admin, "error_detail__icontains"),
            (req_admin, "result_draft__saved_symptoms_snapshot__icontains"),
            (req_admin, "appointment__reason__icontains"),
        ]
        for model_admin, lookup in blocked_lookups:
            self.assertFalse(
                model_admin.lookup_allowed(lookup, "SENSITIVE", request=staff_req),
                f"Staff should not be allowed to filter via {lookup}",
            )

        self.assertTrue(
            draft_admin.lookup_allowed(
                "saved_symptoms_snapshot__icontains", "SENSITIVE", request=su_req
            )
        )

        self.client.force_login(self.staff_monitor)
        changelist_url = reverse("admin:medical_scribe_consultationdraft_changelist")
        res = self.client.get(
            f"{changelist_url}?appointment__reason__icontains=SECRET_BOOKING_REASON"
        )
        self.assertIn(res.status_code, (302, 400))

    def test_superuser_sees_full_content_but_cannot_add_change_or_delete(self):
        self.client.force_login(self.superuser)

        draft_detail_url = reverse(
            "admin:medical_scribe_consultationdraft_change", args=[self.draft.pk]
        )
        res_draft = self.client.get(draft_detail_url)
        self.assertEqual(res_draft.status_code, 200)
        draft_body = res_draft.content.decode("utf-8")
        self.assertIn("SENSITIVE_PAYLOAD_TEXT", draft_body)
        self.assertIn("item_secret_1", draft_body)
        self.assertIn("item_deselected_2", draft_body)
        self.assertIn("SENSITIVE_DOCTOR_SAVED_NOTE", draft_body)

        res_req = self.client.get(
            reverse(
                "admin:medical_scribe_draftgenerationrequest_change",
                args=[self.failed_req.pk],
            )
        )
        self.assertEqual(res_req.status_code, 200)
        req_body = res_req.content.decode("utf-8")
        self.assertIn("SECRET_IDEM_KEY_FAILED", req_body)
        self.assertIn("SENSITIVE_ERROR_DETAIL_TRACE", req_body)

        res_snap = self.client.get(
            reverse(
                "admin:medical_scribe_draftsourcesnapshot_change",
                args=[self.snapshot.pk],
            )
        )
        self.assertEqual(res_snap.status_code, 200)
        self.assertIn("SENSITIVE_CHAT_SNAPSHOT_TEXT", res_snap.content.decode("utf-8"))

        draft_add_url = reverse("admin:medical_scribe_consultationdraft_add")
        draft_delete_url = reverse(
            "admin:medical_scribe_consultationdraft_delete", args=[self.draft.pk]
        )
        self.assertEqual(self.client.get(draft_add_url).status_code, 403)
        self.assertEqual(self.client.get(draft_delete_url).status_code, 403)
        self.assertEqual(
            self.client.post(draft_detail_url, {"status": "DISMISSED"}).status_code,
            403,
        )
