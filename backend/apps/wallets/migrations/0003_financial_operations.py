from pathlib import Path

from django.db import migrations

SQL = Path(__file__).with_name("0003_financial_operations.sql").read_text(encoding="utf-8")


class Migration(migrations.Migration):
    dependencies = [("wallets", "0002_integrity")]
    operations = [migrations.RunSQL(SQL)]
