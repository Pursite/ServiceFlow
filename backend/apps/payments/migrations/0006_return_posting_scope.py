from pathlib import Path

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("payments", "0005_preview_boundary")]
    operations = [migrations.RunSQL(Path(__file__).with_suffix(".sql").read_text())]
