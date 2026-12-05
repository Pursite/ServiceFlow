# Native development and test setup

Use Ubuntu with Python 3.14, GNU Make, PostgreSQL, and Redis. The repository's
`.python-version` selects the Python 3.14 series. CI records the resulting
patch version. Use Git and a repository checkout with no local `.env` tracked.

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements-dev.txt
python -m pip check
```

Follow the [native service guide](native-services.md) for the managed
PostgreSQL 16 cluster on 5433, Redis accounts and instances, private credentials,
and port troubleshooting. Copy `.env.example` to a private mode-0600 `.env`
for a fresh checkout and fill in the generated credentials.

Tests use the named PostgreSQL targets and start private Redis processes on
Unix sockets. They leave native development Redis services alone.

## Settings and environment

Django, ASGI, WSGI, Celery, and pytest retain `DJANGO_SETTINGS_MODULE=config.settings`.
The settings package selects the environment from the process variable
`SERVICEFLOW_ENV`. An unset variable selects `development`. Unknown, empty,
or conflicting selections fail at startup. A direct settings entry point,
such as `config.settings.test`, requires the corresponding selection.

| Module | Responsibility |
| --- | --- |
| `base.py` | Shared Django, DRF, authentication, session, logging, and Celery defaults and validation helpers. |
| `development.py` | Native loopback PostgreSQL and Redis, file email, and fake SMS. Process variables override a repository-root `.env`. |
| `test.py` | Dedicated `TEST_DB_*` credentials, locmem email, fake SMS, and test-only eager Celery. Local `.env` contributes only `SECRET_KEY` and `TEST_DB_*` values, with process variables taking precedence. |
| `production.py` | Required security configuration, HTTPS and secure cookies, PostgreSQL and Redis TLS, and approved delivery providers. Settings come from the process environment. |

Use `make run`, `make worker`, and `make dispatcher` for development. The
`make test-unit` and `make test-redis` targets set `SERVICEFLOW_ENV=test`.
Set it explicitly when invoking pytest for a dedicated PostgreSQL lane.
Keep `PGHOSTADDR` and `PGSERVICE` unset for tests so libpq uses the configured
loopback endpoint. [Production configuration](release.md#production-settings-and-readiness)

## Start and exercise the API

From the repository root, run Django and, when delivery is configured,
start the worker and dispatcher in separate terminals. PostgreSQL, Redis
Broker and Redis Security start through their systemd units. The commands
below start development processes separately.

```sh
make run
make worker
make dispatcher
```

Enable the Redis Security and Notifications dispatch flags only after schema
and keyring review. For development use fake SMS and the file email backend.
Django tests use locmem email and fake SMS. Use synthetic recipients. For
file email use `install -d -m 700 .local/mail` and start the worker with
`umask 077`. The fake SMS adapter stores values in process for controlled tests.
Use [the Accounts API guide](../api/accounts.md) to bootstrap CSRF, maintain
cookies and exercise the session, OTP and recovery endpoints. For production
routes and configuration, see the [provider runbook](authentication-delivery.md).

## Local Django Admin

Use the [site-owner setup guide](support-authorization.md#configure-the-site-owner) to identify an existing eligible account. If you need a new superuser, `python backend/manage.py createsuperuser` prints its saved ID. Explicitly set `SITE_OWNER_USER_ID` in the local environment and restart Django. Keep `PLATFORM_SUPPORT_ENABLED=false` for ordinary local Admin access.

## Development tooling

The `Makefile` runs tools from `.venv` by default. Run it from the repository
root or use `make -C /path/to/ServiceFlow`. Set `VENV` when using a different
development virtual environment. `.editorconfig` gives editors the same
Python indentation and line endings used by Ruff, plus tabs for Make recipes.

Install the Git hook once, explicitly, from the activated virtual environment:

```sh
source .venv/bin/activate
pre-commit install
pre-commit run --all-files
```

Keep `.venv` active when committing so Git can find the locked tool commands.
Once installed, the hook checks staged files. Use `make pre-commit` to check
all tracked files without installing a hook. It checks Ruff, whitespace,
final newlines, YAML and TOML syntax, conflict markers, files over 500 KiB,
and private key blocks. These checks are read-only and run without PostgreSQL
or Redis.

## Static checks and database-free tests

```sh
make help
make check
make test
```

`make check` combines lint, format validation, Django, OpenAPI, and repository
checks. Run `make lint`, `make format-check`, or `make schema-check` separately
when iterating. `make format` applies Ruff formatting. `make test` runs
`make test-unit` and `make test-redis` with the CI test selections. The three
PostgreSQL-backed jobs run separately in hosted CI or with approved local test
databases. Report the exact lanes you ran in the PR template.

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
| `serviceflow_test` | `postgresql and not (security_db or notifications_db or bookings_db)` |
| `serviceflow_test_security` | `security_db` |
| `serviceflow_test_notifications` | `notifications_db` |
| `serviceflow_test_bookings` | `bookings_db` |

Run `SERVICEFLOW_ENV=test python -m pytest -m 'SELECTION'` only after
verifying the selected target and schema. Accounts Security and Notifications
commit suites require empty tables and perform targeted cleanup. Committed
Booking tests retain protected history within a disposable target. Use an
isolated test database for every suite.

Review new migration sources and lock behavior before schema application.
Check the destination and role, then use `make migrate-plan` to inspect each
target's migration plan.
Only the authorized owner or operator applies local migrations. The tests
never create, migrate, flush, or drop a database. CI has separate
[ephemeral provisioning rules](ci-cd.md).

For tenant service schema and constraint verification, including the
composite foreign keys, use the [Tenant Service Catalog runbook](tenant-service-catalog.md).

Committed Booking races use the separately provisioned disposable
`serviceflow_test_bookings` database. See the [Booking operations guide](booking-operations.md)
for manual local maintenance and verification.

## Localized assets

Install GNU gettext, then run `make localization-build` before developing or
testing translation changes. Run `make localization-check` and
`npm --prefix frontend run check:i18n` to verify the catalogs. For Django-site
fonts in development, run `npm --prefix frontend run package:fonts` after
`npm --prefix frontend ci`. See the
[internationalization guide](../architecture/internationalization.md).

Development uses file email and fake SMS. Use the [provider adapter guide](notification-provider-adapters.md) for test-only transport integration and pinned route checks.

For Wallets isolation, migrations, maintenance and reconciliation, use the
[Wallet operations runbook](wallet-operations.md). Keep synthetic evidence and
isolated test database credentials separate from the development database.

Run Ticket concurrency checks on the approved disposable `serviceflow_test_tickets` target. Tests use temporary private media and synthetic data. See the [operational settings and cleanup command](ticket-operations.md).

See [ticket conversations](../architecture/ticket-conversations.md) and [reporting and authorization](../architecture/reports.md) for the corresponding API, localization, and verification contracts.

For local Backoffice setup, configure the existing owner Account and
Security Redis, then enable the owner workspace explicitly. See
[owner Backoffice authentication](owner-authentication.md).
