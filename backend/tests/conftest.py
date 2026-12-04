import secrets
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from shutil import which
from subprocess import DEVNULL, Popen, TimeoutExpired
from time import monotonic, sleep

import pytest
from apps.accounts.security.repository import SecurityRepository
from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry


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


@contextmanager
def _native_redis(socket_path, *, acl_file=None, password=None):
    binary = which("redis-server")
    if binary is None:
        pytest.skip("Native redis-server is required for Security script tests.")
    with (
        Popen(
            [
                binary,
                "--port",
                "0",
                "--dir",
                str(socket_path.parent),
                "--unixsocket",
                str(socket_path),
                "--unixsocketperm",
                "700",
                "--save",
                "",
                "--appendonly",
                "no",
                "--maxmemory",
                "16mb",
                "--maxmemory-policy",
                "noeviction",
                *(["--aclfile", str(acl_file)] if acl_file else []),
            ],
            stdout=DEVNULL,
            stderr=DEVNULL,
        ) as server,
        closing(
            Redis(
                unix_socket_path=str(socket_path),
                username="serviceflow" if acl_file else None,
                password=password,
                retry=Retry(NoBackoff(), 0),
                socket_connect_timeout=0.25,
                socket_timeout=0.25,
                decode_responses=True,
            )
        ) as client,
    ):
        try:
            deadline = monotonic() + 4
            while monotonic() < deadline and server.poll() is None:
                try:
                    if client.ping():
                        break
                except RedisError:
                    sleep(0.02)
            else:
                pytest.fail("The isolated Redis process did not start.")
            yield SecurityRepository(client)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=4)
                except TimeoutExpired:
                    server.kill()
                    server.wait(timeout=4)


@pytest.fixture
def isolated_redis(tmp_path_factory):
    """Return a context factory that can restart a dedicated disposable Redis."""
    directory = tmp_path_factory.mktemp("security")
    profiles = Path(__file__).resolve().parents[2] / "scripts/dev/redis"

    def start(profile=None):
        if profile is None:
            return _native_redis(directory / "redis.sock")
        if profile not in {"broker", "security", "cache"}:
            raise ValueError("Unknown ServiceFlow Redis profile.")
        password = secrets.token_hex(32)
        digest = sha256(password.encode()).hexdigest()
        instance_dir = directory / profile
        instance_dir.mkdir(mode=0o700, exist_ok=True)
        path = instance_dir / "users.acl"
        template = (profiles / f"{profile}.acl.in").read_text(encoding="utf-8")
        path.write_text(template.replace("@PASSWORD_HASH@", f"#{digest}"), encoding="utf-8")
        path.chmod(0o600)
        return _native_redis(instance_dir / "redis.sock", acl_file=path, password=password)

    return start


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Classify database tests from their fixture requirements before lane deselection."""
    dedicated_fixtures = {
        "committed_bookings": pytest.mark.bookings_db,
        "committed_payments": pytest.mark.payments_db,
        "committed_tickets": pytest.mark.tickets_db,
        "committed_wallets": pytest.mark.wallets_db,
        "disposable_security_sql": pytest.mark.security_db,
        "notifications_commit_db": pytest.mark.notifications_db,
    }
    database_fixtures = {
        *dedicated_fixtures,
        "serviceflow_db",
        "django_db_setup",
        "db",
        "transactional_db",
    }
    for item in items:
        fixtures = set(item.fixturenames)
        requires_database = fixtures & database_fixtures or item.get_closest_marker("django_db")
        if requires_database and not item.get_closest_marker("postgresql"):
            raise pytest.UsageError(f"{item.nodeid} uses a database fixture without postgresql")
        dedicated = fixtures & dedicated_fixtures.keys()
        if len(dedicated) > 1:
            raise pytest.UsageError(f"{item.nodeid} requires incompatible dedicated databases")
        for fixture in dedicated:
            item.add_marker(dedicated_fixtures[fixture])
