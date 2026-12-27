import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("medconnectapp", "0030_payment_paid_at_and_index"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ConsultationDraft",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("version_number", models.PositiveIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("READY", "Ready"),
                            ("APPROVED", "Approved"),
                            ("DISMISSED", "Dismissed"),
                        ],
                        default="READY",
                        max_length=20,
                    ),
                ),
                ("input_hash", models.CharField(blank=True, default="", max_length=64)),
                (
                    "config_hash",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "model_name",
                    models.CharField(blank=True, default="", max_length=100),
                ),
                (
                    "prompt_version",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "schema_version",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "verifier_mode",
                    models.CharField(blank=True, default="", max_length=32),
                ),
                ("input_tokens", models.PositiveIntegerField(blank=True, null=True)),
                ("output_tokens", models.PositiveIntegerField(blank=True, null=True)),
                ("latency_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("validation_drop_counts", models.JSONField(blank=True, default=dict)),
                ("structured_payload", models.JSONField(blank=True, default=dict)),
                ("selected_item_ids", models.JSONField(blank=True, default=list)),
                ("deselected_item_ids", models.JSONField(blank=True, default=list)),
                ("saved_symptoms_snapshot", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("dismissed_at", models.DateTimeField(blank=True, null=True)),
                (
                    "appointment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="consultation_drafts",
                        to="medconnectapp.appointment",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="consultation_drafts",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="DraftGenerationRequest",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("idempotency_key", models.CharField(max_length=128)),
                ("force_regenerate", models.BooleanField(default=False)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("QUEUED", "Queued"),
                            ("PROCESSING", "Processing"),
                            ("SUCCEEDED", "Succeeded"),
                            ("FAILED", "Failed"),
                        ],
                        default="QUEUED",
                        max_length=20,
                    ),
                ),
                (
                    "active_slot",
                    models.BooleanField(blank=True, default=True, null=True),
                ),
                ("reused_existing_draft", models.BooleanField(default=False)),
                ("error_code", models.CharField(blank=True, default="", max_length=64)),
                (
                    "error_detail",
                    models.CharField(blank=True, default="", max_length=255),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                (
                    "appointment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scribe_generation_requests",
                        to="medconnectapp.appointment",
                    ),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scribe_generation_requests",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "result_draft",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="serving_requests",
                        to="medical_scribe.consultationdraft",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.AddField(
            model_name="consultationdraft",
            name="origin_request",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="created_draft",
                to="medical_scribe.draftgenerationrequest",
            ),
        ),
        migrations.CreateModel(
            name="DraftSourceSnapshot",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("source_ref", models.CharField(max_length=32)),
                (
                    "source_type",
                    models.CharField(
                        choices=[
                            ("BOOKING_REASON", "Booking Reason"),
                            ("CHAT_MESSAGE", "Chat Message"),
                        ],
                        max_length=32,
                    ),
                ),
                ("external_source_id", models.CharField(max_length=128)),
                (
                    "speaker_role",
                    models.CharField(
                        choices=[("PATIENT", "Patient"), ("DOCTOR", "Doctor")],
                        max_length=20,
                    ),
                ),
                ("source_timestamp", models.DateTimeField(blank=True, null=True)),
                (
                    "source_version",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("content_snapshot", models.TextField(blank=True, default="")),
                (
                    "source_status",
                    models.CharField(
                        choices=[
                            ("CURRENT", "Current"),
                            ("EDITED", "Edited"),
                            ("DELETED", "Deleted"),
                        ],
                        default="CURRENT",
                        max_length=20,
                    ),
                ),
                ("content_redacted", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "draft",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="source_snapshots",
                        to="medical_scribe.consultationdraft",
                    ),
                ),
            ],
            options={
                "ordering": ["draft_id", "source_ref"],
            },
        ),
        migrations.AddIndex(
            model_name="draftgenerationrequest",
            index=models.Index(
                fields=["appointment", "status", "created_at"],
                name="idx_scribe_req_appt_status",
            ),
        ),
        migrations.AddIndex(
            model_name="draftgenerationrequest",
            index=models.Index(
                fields=["requested_by", "created_at"],
                name="idx_scribe_req_actor_created",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftgenerationrequest",
            constraint=models.UniqueConstraint(
                fields=("appointment", "active_slot"), name="uniq_scribe_req_live_appt"
            ),
        ),
        migrations.AddConstraint(
            model_name="draftgenerationrequest",
            constraint=models.UniqueConstraint(
                fields=("appointment", "idempotency_key"),
                name="uniq_scribe_req_idempotency",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftgenerationrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("active_slot", True),
                        ("active_slot__isnull", False),
                        ("status__in", ["QUEUED", "PROCESSING"]),
                    ),
                    models.Q(
                        ("active_slot__isnull", True),
                        ("status__in", ["SUCCEEDED", "FAILED"]),
                    ),
                    _connector="OR",
                ),
                name="chk_scribe_req_active_slot",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftgenerationrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(("idempotency_key", ""), _negated=True),
                name="chk_scribe_req_idem_nonempty",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftgenerationrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("result_draft__isnull", False), ("status", "SUCCEEDED")),
                    models.Q(
                        models.Q(("status", "SUCCEEDED"), _negated=True),
                        ("result_draft__isnull", True),
                        ("reused_existing_draft", False),
                    ),
                    _connector="OR",
                ),
                name="chk_scribe_req_result_state",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftgenerationrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("force_regenerate", True),
                    ("reused_existing_draft", True),
                    _negated=True,
                ),
                name="chk_scribe_req_no_force_reuse",
            ),
        ),
        migrations.AddIndex(
            model_name="consultationdraft",
            index=models.Index(
                fields=[
                    "appointment",
                    "created_by",
                    "status",
                    "input_hash",
                    "config_hash",
                ],
                name="idx_scribe_draft_cache_lookup",
            ),
        ),
        migrations.AddIndex(
            model_name="consultationdraft",
            index=models.Index(
                fields=["appointment", "status", "version_number"],
                name="idx_scribe_draft_appt_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="consultationdraft",
            constraint=models.UniqueConstraint(
                fields=("appointment", "version_number"),
                name="uniq_scribe_draft_appt_ver",
            ),
        ),
        migrations.AddConstraint(
            model_name="consultationdraft",
            constraint=models.CheckConstraint(
                condition=models.Q(("version_number__gte", 1)),
                name="chk_scribe_draft_ver_pos",
            ),
        ),
        migrations.AddConstraint(
            model_name="consultationdraft",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["READY", "APPROVED", "DISMISSED"])),
                name="chk_scribe_draft_status",
            ),
        ),
        migrations.AddIndex(
            model_name="draftsourcesnapshot",
            index=models.Index(
                fields=["source_type", "external_source_id"],
                name="idx_scribe_src_type_ext",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftsourcesnapshot",
            constraint=models.UniqueConstraint(
                fields=("draft", "source_ref"), name="uniq_scribe_src_draft_ref"
            ),
        ),
        migrations.AddConstraint(
            model_name="draftsourcesnapshot",
            constraint=models.UniqueConstraint(
                fields=("draft", "source_type", "external_source_id"),
                name="uniq_scribe_src_draft_ext",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftsourcesnapshot",
            constraint=models.CheckConstraint(
                condition=models.Q(("source_ref", ""), _negated=True),
                name="chk_scribe_src_ref_nonempty",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftsourcesnapshot",
            constraint=models.CheckConstraint(
                condition=models.Q(("external_source_id", ""), _negated=True),
                name="chk_scribe_src_ext_nonempty",
            ),
        ),
        migrations.AddConstraint(
            model_name="draftsourcesnapshot",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("content_redacted", False),
                    models.Q(("content_snapshot", ""), ("source_status", "DELETED")),
                    _connector="OR",
                ),
                name="chk_scribe_src_redacted",
            ),
        ),
    ]
