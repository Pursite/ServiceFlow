from pathlib import Path

from django.db import migrations

SQL = Path(__file__).with_name("0004_source_integrity.sql").read_text(encoding="utf-8")


class Migration(migrations.Migration):
    dependencies = [("wallets", "0003_financial_operations"), ("tenants", "0010_payout_integrity")]
    operations = [migrations.RunSQL(SQL)]
