# Native development and test setup

Use Ubuntu with Python 3.14, PostgreSQL, and Redis. The repository's
`.python-version` selects the Python 3.14 series. CI records the resulting
patch version. Use Git and a repository checkout with no local `.env` tracked.

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements-dev.txt
python -m pip check
```

Provision only missing resources after reviewing
[the native PostgreSQL and Redis instructions](../architecture/accounts.md#native-postgresql-and-redis).
Copy `.env.example` to `.env` for a new setup, set mode 0600, and enter local
credentials. Match the actual PostgreSQL port. The example uses 5432, while
the original developer's user-owned PostgreSQL cluster uses 5433.

Use separate loopback Redis processes for broker, Security, and optional
Cache. Common local ports are 6379, 6381, and 6382. Use `noeviction` for
Security and preserve its distinct endpoint. Inspect each listener using
`redis-cli -h 127.0.0.1 -p PORT PING`. Tests start private Unix-socket
processes through pytest and leave native development services alone.

## Start and exercise the API

From the repository root, run Django and, when delivery is configured,
start the worker and dispatcher in separate terminals.

```sh
python backend/manage.py runserver 127.0.0.1:8001
PYTHONPATH=backend celery -A config.celery:app worker -Q notifications --loglevel WARNING
python backend/manage.py dispatch_notifications
```

Enable the Redis Security and Notifications dispatch flags only after schema
and keyring review. For development use fake SMS and the file email backend.
Django tests use locmem email and fake SMS. Use synthetic recipients. For
file email use `install -d -m 700 .local/mail` and start the worker with
`umask 077`. The fake SMS adapter stores values in process for controlled tests.
Use [the Accounts API guide](../api/accounts.md) to bootstrap CSRF, maintain
cookies and exercise the session, OTP and recovery endpoints.

## Static checks and database-free tests

```sh
ruff check .
ruff format --check .
python backend/manage.py check
python backend/manage.py spectacular --validate --fail-on-warn >/dev/null
python scripts/ci/check-repository.py
SERVICEFLOW_ENV=test python scripts/ci/run-tests.py unit
SERVICEFLOW_ENV=test python scripts/ci/run-tests.py redis
```

Configure the local test environment before invoking Django. The isolated Redis
lane requires the native `redis-server` executable. It does not use the local
configured Redis broker. For PyCharm, select `.venv/bin/python`, mark
`backend/` as Sources Root, and run pytest from the repository root with
`SERVICEFLOW_ENV=test`. Pytest already includes the backend source path.

## PostgreSQL integration and schema ownership

Use dedicated databases and same-named login roles with passwords supplied
privately. Choose the target's `TEST_DB_NAME`, `TEST_DB_USER`, and
`TEST_DB_PASSWORD` together in the process environment or local `.env`.
Reroute the test password when changing the target. Test roles may own
only their test database and must lack superuser, database creation,
role creation, replication and bypass-RLS privileges. Remove public
connection access to `serviceflow` and confirm test roles cannot connect to it.

| Target | Pytest marker selection |
| --- | --- |
| `serviceflow_test` | `postgresql and not (security_db or notifications_db)` |
| `serviceflow_test_security` | `security_db` |
| `serviceflow_test_notifications` | `notifications_db` |

Run `SERVICEFLOW_ENV=test python -m pytest -m 'SELECTION'` only after
verifying the selected target and schema. The two dedicated commit suites
require empty tables and perform targeted cleanup. Never use a development
or production database for either suite.

Review new migration sources and lock behavior before schema application.
Check the destination, role, and `migrate --plan` separately for each target.
Only the authorized owner or operator applies local migrations. The tests
never create, migrate, flush, or drop a database. CI has separate
[ephemeral provisioning rules](ci-cd.md).
