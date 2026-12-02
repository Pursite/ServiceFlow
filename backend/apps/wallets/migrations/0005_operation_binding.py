from pathlib import Path

from django.db import migrations

SQL = Path(__file__).with_name("0005_operation_binding.sql").read_text(encoding="utf-8")


class Migration(migrations.Migration):
    dependencies = [("wallets", "0004_source_integrity")]
    operations = [migrations.RunSQL(SQL)]
