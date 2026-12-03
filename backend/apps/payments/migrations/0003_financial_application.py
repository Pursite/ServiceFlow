from pathlib import Path

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0002_integrity"),
        ("wallets", "0006_payment_evidence"),
    ]
    operations = [migrations.RunSQL(Path(__file__).with_suffix(".sql").read_text())]
