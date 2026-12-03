from pathlib import Path

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bookings", "0004_history_and_scope_integrity")]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="admission_mode",
            field=models.CharField(
                choices=[("LEGACY", "Legacy"), ("PREVIEW", "Preview"), ("CHECKOUT", "Checkout")],
                default="LEGACY",
                max_length=8,
            ),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="booking",
            name="admission_mode",
            field=models.CharField(
                choices=[("LEGACY", "Legacy"), ("PREVIEW", "Preview"), ("CHECKOUT", "Checkout")],
                default="PREVIEW",
                max_length=8,
            ),
        ),
        migrations.RunSQL(Path(__file__).with_suffix(".sql").read_text()),
    ]
