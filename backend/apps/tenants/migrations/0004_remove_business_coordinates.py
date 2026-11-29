from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("tenants", "0003_tenantlegaldetails_and_more")]
    operations = [
        migrations.RemoveConstraint(
            model_name="businesslocation",
            name="tenant_coordinates_ck",
        ),
        migrations.RunSQL(
            sql=(
                "ALTER TABLE tenants_businesslocation "
                "DROP COLUMN latitude RESTRICT, DROP COLUMN longitude RESTRICT"
            ),
            reverse_sql=(
                "ALTER TABLE tenants_businesslocation "
                "ADD COLUMN latitude numeric(8, 6), ADD COLUMN longitude numeric(9, 6)"
            ),
            state_operations=[
                migrations.RemoveField(model_name="businesslocation", name="latitude"),
                migrations.RemoveField(model_name="businesslocation", name="longitude"),
            ],
        ),
    ]
