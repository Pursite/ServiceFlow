import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0002_tenant_services"),
        ("tenants", "0004_remove_business_coordinates"),
    ]

    operations = [
        migrations.AddField(
            model_name="profession",
            name="medical_discipline",
            field=models.CharField(
                blank=True,
                choices=[("MEDICAL", "Medical"), ("DENTAL", "Dental"), ("ALLIED", "Allied health")],
                max_length=7,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="servicetemplate",
            name="is_medical_appointment",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="staffservice",
            name="price_tomans",
            field=models.PositiveBigIntegerField(
                null=True, validators=[django.core.validators.MaxValueValidator(999999999)]
            ),
        ),
        migrations.AddConstraint(
            model_name="profession",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("medical_discipline__isnull", True),
                    ("medical_discipline__in", ["MEDICAL", "DENTAL", "ALLIED"]),
                    _connector="OR",
                ),
                name="catalog_profession_medical_discipline_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="staffservice",
            constraint=models.CheckConstraint(
                condition=models.Q(price_tomans__range=(0, 999999999)),
                name="offering_toman_price_ck",
            ),
        ),
    ]
