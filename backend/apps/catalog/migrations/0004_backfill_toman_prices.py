import django.core.validators
from django.db import migrations, models


def backfill(apps, schema_editor):
    alias = schema_editor.connection.alias
    Tenant = apps.get_model("tenants", "Tenant")
    Offering = apps.get_model("catalog", "StaffService")
    if (
        Tenant.objects.using(alias)
        .exclude(service_currency_code__in=["IRR"])
        .exclude(service_currency_code__isnull=True)
        .exists()
    ):
        raise ValueError("Resolve every non-IRR tenant configuration before applying the cutover.")
    rows = Offering.objects.using(alias).select_related("tenant").order_by("pk")
    batch = []
    for row in rows.iterator(chunk_size=1000):
        tenant = row.tenant
        exponent = tenant.service_currency_minor_units
        if tenant.service_currency_code != "IRR" or exponent not in (0, 2, 3):
            raise ValueError("An offering lacks valid legacy IRR metadata.")
        tomans, remainder = divmod(row.price_minor_units, 10**exponent * 10)
        if remainder or not 0 <= tomans <= 999_999_999:
            raise ValueError("A legacy amount is not an exact supported whole-toman price.")
        row.price_tomans = tomans
        batch.append(row)
        if len(batch) == 1000:
            Offering.objects.using(alias).bulk_update(batch, ["price_tomans"])
            batch.clear()
    if batch:
        Offering.objects.using(alias).bulk_update(batch, ["price_tomans"])
    for row in rows.iterator(chunk_size=1000):
        if row.price_minor_units != row.price_tomans * 10 ** (
            row.tenant.service_currency_minor_units + 1
        ):
            raise ValueError("An offering failed price reconciliation.")


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_expand_medical_catalog_and_toman_prices"),
        ("tenants", "0005_medical_classification"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="staffservice",
            name="price_tomans",
            field=models.PositiveBigIntegerField(
                validators=[django.core.validators.MaxValueValidator(999999999)]
            ),
        ),
    ]
