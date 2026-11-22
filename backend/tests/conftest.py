import pytest
from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor


@pytest.fixture(scope="session")
def django_db_setup(django_db_blocker):
    """Reuse the provisioned schema. Never create, migrate, flush, or drop a database."""
    if not settings.TESTING:
        pytest.fail("PostgreSQL tests require SERVICEFLOW_ENV=test.")
    target = settings.DATABASES["default"]
    with django_db_blocker.unblock(), connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT current_database(), current_user,
                   NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
            FROM pg_roles WHERE rolname = current_user
            """
        )
        if cursor.fetchone() != (target["NAME"], target["USER"], True):
            pytest.fail("Connected to an unexpected test database or privileged role.")
        cursor.execute(
            """
            SELECT has_database_privilege(current_user, oid, 'CONNECT')
            FROM pg_database WHERE datname = 'serviceflow'
            """
        )
        if cursor.fetchone() == (True,):
            pytest.fail("Test role must not have access to the development database.")

        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            pytest.fail("The isolated test database needs its reviewed migrations applied first.")


@pytest.fixture
def serviceflow_db(django_db_setup, django_db_blocker):
    """Run integration writes in a transaction rolled back by this fixture."""
    with django_db_blocker.unblock(), transaction.atomic():
        try:
            yield
        finally:
            transaction.set_rollback(True)
