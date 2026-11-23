import pytest


@pytest.fixture
def disposable_security_sql(django_db_setup, django_db_blocker, settings):
    """Real recovery commits across transactions. Keep this away from a shared test DB."""
    if settings.DATABASES["default"]["NAME"] != "serviceflow_test_security":
        pytest.skip("Provision and migrate the dedicated serviceflow_test_security database.")
    from apps.accounts.models import (
        OtpRedemptionReceipt,
        PhoneOwnershipRevision,
        SecurityAdmission,
        SecurityRuntimeState,
    )
    from django.db import connection

    with django_db_blocker.unblock():
        models = (
            OtpRedemptionReceipt,
            PhoneOwnershipRevision,
            SecurityAdmission,
            SecurityRuntimeState,
        )
        tables = set(connection.introspection.table_names())
        assert all(model._meta.db_table in tables for model in models), "Apply the reviewed schema."
        assert not any(model.objects.exists() for model in models), (
            "Expected an empty Security schema."
        )
        try:
            yield
        finally:
            for model in models:
                model.objects.all().delete()
