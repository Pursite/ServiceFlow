import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_expand_medical_catalog_and_toman_prices"),
        ("tenants", "0004_remove_business_coordinates"),
    ]

    operations = [
        migrations.CreateModel(
            name="TenantMedicalSpecialty",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
            ],
        ),
        migrations.AddField(
            model_name="tenant",
            name="medical_business_type",
            field=models.CharField(
                blank=True,
                choices=[
                    ("MEDICAL_PRACTICE", "Medical practice"),
                    ("MEDICAL_CLINIC", "Medical clinic"),
                    ("DENTAL_PRACTICE", "Dental practice"),
                    ("DENTAL_CLINIC", "Dental clinic"),
                    ("ALLIED_HEALTH_PRACTICE", "Allied health practice"),
                    ("ALLIED_HEALTH_CENTER", "Allied health center"),
                ],
                max_length=24,
                null=True,
            ),
        ),
        migrations.AddConstraint(
            model_name="tenant",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("medical_business_type__isnull", True),
                    (
                        "medical_business_type__in",
                        [
                            "MEDICAL_PRACTICE",
                            "MEDICAL_CLINIC",
                            "DENTAL_PRACTICE",
                            "DENTAL_CLINIC",
                            "ALLIED_HEALTH_PRACTICE",
                            "ALLIED_HEALTH_CENTER",
                        ],
                    ),
                    _connector="OR",
                ),
                name="tenant_medical_business_type_ck",
            ),
        ),
        migrations.AddField(
            model_name="tenantmedicalspecialty",
            name="profession",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, to="catalog.profession"
            ),
        ),
        migrations.AddField(
            model_name="tenantmedicalspecialty",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="medical_specialties",
                to="tenants.tenant",
            ),
        ),
        migrations.AddConstraint(
            model_name="tenantmedicalspecialty",
            constraint=models.UniqueConstraint(
                fields=("tenant", "profession"), name="tenant_medical_specialty_once"
            ),
        ),
    ]
