from datetime import timedelta

from django.db import migrations, models


def backfill_appointment_end(apps, schema_editor):
    Appointment = apps.get_model("medconnectapp", "Appointment")
    appointments = list(Appointment.objects.filter(end__isnull=True))
    for appt in appointments:
        appt.end = appt.start + timedelta(minutes=15)
    if appointments:
        Appointment.objects.bulk_update(appointments, ["end"])


class Migration(migrations.Migration):

    dependencies = [
        ("medconnectapp", "0027_add_composite_indexes"),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name="appointment",
            name="idx_appt_doc_act_stat_start",
        ),
        migrations.RemoveIndex(
            model_name="appointment",
            name="idx_appt_user_active_start",
        ),
        migrations.AddField(
            model_name="appointment",
            name="end",
            field=models.DateTimeField(null=True),
        ),
        migrations.RunPython(backfill_appointment_end, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="appointment",
            name="end",
            field=models.DateTimeField(),
        ),
        migrations.AddIndex(
            model_name="appointment",
            index=models.Index(
                fields=["doctor", "active", "status", "start", "end"],
                name="idx_appt_doc_act_stat_start",
            ),
        ),
        migrations.AddIndex(
            model_name="appointment",
            index=models.Index(
                fields=["user", "active", "status", "start", "end"],
                name="idx_appt_user_active_start",
            ),
        ),
    ]
