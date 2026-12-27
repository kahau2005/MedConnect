from django.db import migrations, models


def backfill_payment_paid_at(apps, schema_editor):
    Payment = apps.get_model("medconnectapp", "Payment")
    paid_payments = list(
        Payment.objects.filter(status="PAID", paid_at__isnull=True)
    )
    for payment in paid_payments:
        payment.paid_at = payment.updated_at
    if paid_payments:
        Payment.objects.bulk_update(paid_payments, ["paid_at"])


class Migration(migrations.Migration):

    dependencies = [
        ("medconnectapp", "0029_optimize_fk_and_composite_indexes"),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name="payment",
            name="idx_pay_act_stat_created_amt",
        ),
        migrations.AddField(
            model_name="payment",
            name="paid_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_payment_paid_at, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="payment",
            index=models.Index(
                fields=["active", "status", "paid_at", "total_amount"],
                name="idx_pay_act_stat_paid_amt",
            ),
        ),
    ]
