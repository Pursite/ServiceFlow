from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0004_backfill_toman_prices"),
        ("tenants", "0006_iran_market_constraints"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="staffservice",
            name="offering_commercial_bounds_ck",
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE "catalog_staffservice" DROP COLUMN "price_minor_units" RESTRICT'
                )
            ],
            state_operations=[
                migrations.RemoveField(model_name="staffservice", name="price_minor_units")
            ],
        ),
        migrations.AddConstraint(
            model_name="staffservice",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("buffer_after_minutes__range", (0, 180)),
                    ("buffer_before_minutes__range", (0, 180)),
                    ("duration_minutes__range", (1, 720)),
                    ("price_tomans__range", (0, 999999999)),
                    ("revision__gte", 1),
                ),
                name="offering_commercial_bounds_ck",
            ),
        ),
        migrations.RemoveConstraint(model_name="staffservice", name="offering_toman_price_ck"),
    ]
