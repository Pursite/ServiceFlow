
# ServiceFlow

ServiceFlow is a multi-tenant appointment booking and service management platform in development. The backend uses Django REST Framework. React is planned.

The platform is designed for barbershops, beauty salons, massage studios, and other personal-service businesses.

## Project Goals

- Secure user authentication using email/password or phone OTP.
- Verified customer profiles and account management.
- Business discovery by country and city.
- Service and staff management.
- Appointment scheduling and availability management.
- Prevention of overlapping bookings.
- Online booking deposits and payment verification.
- Tenant-isolated business management.

## Technology Stack

### Backend
- Python 3.14
- Django 5.2 LTS
- Django REST Framework
- PostgreSQL
- Redis and Celery for authentication delivery

### Planned frontend
- React and Vite

### Development
- Native PostgreSQL and Redis on Ubuntu
- Git and GitHub
- Pytest
- Ruff
- GitHub Actions ([CI and release preparation](docs/engineering/ci-cd.md))

## Architecture

ServiceFlow follows a modular monolith architecture.

The backend uses Django applications organized by business domains.

Multi-tenancy will initially use a shared PostgreSQL database and shared schema.

## Project Structure

```text
ServiceFlow/
├── backend/
│   ├── apps/
│   │   ├── accounts/
│   │   ├── common/
│   │   └── notifications/
│   ├── config/
│   └── manage.py
├── .github/
├── scripts/ci/
├── docs/
└── README.md
```

## Development Status

**Status: Accounts API and Notifications outbox**

Public Accounts workflows use Django sessions, explicit CSRF, Redis-first
OTP, and the PostgreSQL Notifications outbox. Email registration is anonymous
until verification. See the [Accounts API contract](docs/api/accounts.md).
Accounts migration 0003 requires owner review and application on each target
before running recovery or the PostgreSQL integration suite. Real provider
integrations remain outside this checkpoint.

## Native development on Ubuntu

1. Use Python 3.14 in `.venv` and install the pinned packages with
   `python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements-dev.txt`. The project uses Django
   5.2.19.
2. Use native PostgreSQL and Redis. If servers are absent, an administrator can
   provision `postgresql` and `redis-server` using Ubuntu packages. Prefer the
   installed PostgreSQL major. This environment uses a user-owned PostgreSQL 16
   cluster on port 5433 and the native Redis 7 service. Confirm loopback
   listeners with `ss -ltn`, PostgreSQL with
   `pg_isready -h 127.0.0.1 -p 5433`, and Redis with
   `redis-cli -h 127.0.0.1 -p 6379 PING`.
3. For a new checkout, copy `.env.example` to `.env`, restrict it with
   `chmod 600 .env`, and generate independent secrets. Keep existing secrets
   when switching endpoints. Use `serviceflow` for development and
   `serviceflow_test` for tests, each with its own role and password.
   Set the database ports to the native PostgreSQL port and use
   `redis://127.0.0.1:6379/14` for the development broker.
4. With the verified development settings, apply the reviewed migration
   with `python backend/manage.py migrate` once authorized. Provision the
   test schema separately on the owner-approved test target.
   The pytest runner assumes both database provisioning and test migrations
   are handled explicitly. See the [native service and test instructions](docs/architecture/accounts.md#native-postgresql-and-redis).
5. Start Django and the worker in separate terminals with the virtual
   environment active, from the repository root:

   ```sh
   python backend/manage.py runserver
   PYTHONPATH=backend celery -A config.celery:app worker -Q notifications --loglevel WARNING
   ```

   After the Notifications schema is approved and applied, configure both
   notification keyrings, turn on `NOTIFICATIONS_DISPATCH_ENABLED`, and run
   `python backend/manage.py dispatch_notifications` in a third terminal.
   Add `--once` to run one polling iteration. Keep the dispatcher off while
   migrations or integration verification are pending.
6. For local email capture, create a private directory with
   `install -d -m 700 .local/mail` and start the worker with `umask 077`.
   Inspect synthetic mail in `.local/mail/` and remove it when finished.
   Development SMS uses the in-process fake adapter. Inspect the safe delivery
   outcome and attempt count in PostgreSQL. The daemon records no raw SMS message
   or OTP. Tests can inspect the fake adapter's messages in their own process.

Redis service operations use Ubuntu's service manager. Inspect with
`systemctl status redis-server` and `redis-cli -h 127.0.0.1 -p 6379 PING`.
An administrator can use `sudo systemctl start redis-server`,
`sudo systemctl stop redis-server`, or `sudo systemctl restart redis-server`
when authorized. On shared hosts, coordinate restarts with other users of Redis.

## Redis workloads

The existing Celery broker uses the native loopback service on port 6379.
Redis Security and the optional cache use separate native instances. The
example configuration proposes ports 6381 and 6382 respectively. Redis Security
requires loopback, a memory cap, and `noeviction`, with AOF and snapshots
disabled. Leave the system Redis service unchanged. The optional cache may use
`allkeys-lru` and is disabled when its URL is absent.

Keep `ACCOUNTS_REDIS_SECURITY_ENABLED=false` until the owner reviews and applies
the Accounts schema expansion and the integration gates pass. Configure the
independent phone ownership HMAC key and the existing keyrings before enabling
Security. The new models and recovery procedure are documented in the
[Accounts architecture](docs/architecture/accounts.md).

To run the Redis script tests, use
`SERVICEFLOW_ENV=test python -m pytest -m 'redis and not postgresql'`. They start disposable native
Redis processes on private Unix sockets and do not connect to the system broker.

## Accounts and Notifications verification

Run the database-free suite and the isolated Redis tests before schema approval:

```sh
SERVICEFLOW_ENV=test python -m pytest -m 'not postgresql'
```

The full suite requires approved Accounts and Notifications migrations on
dedicated test databases. The committed worker and concurrency tests require
`serviceflow_test_notifications`. The Accounts Security commit/restart tests
require `serviceflow_test_security`. Use each database's matching limited role
and isolated Redis processes. See the
[architecture and schema gates](docs/architecture/accounts.md#notifications-outbox)
before applying or running schema-dependent tests.

Check the broker through its own loopback endpoint with
`redis-cli -h 127.0.0.1 -p 6379 -n 14 PING`. Check Security separately at its
configured endpoint, normally port 6381. These checks verify connectivity only.

## Security

Security is a core project requirement.

The Accounts API uses database-backed sessions, explicit CSRF on unsafe
requests, request validation, Redis-backed OTP and durable rate limits, and
PostgreSQL identity constraints. Public email login requires verification.
Username login serves Django Admin staff. Phone-first accounts can remain
passwordless. Password recovery and contact changes require trusted proof.

Start at `/api/v1/auth/csrf/` and fetch the OpenAPI document at
`/api/v1/schema/`. For registration, phone login, resend, identity changes,
passwords, and session handling, follow the
[Accounts API reference](docs/api/accounts.md).

Secrets and credentials must never be committed to version control.

## Documentation

- [Accounts and Notifications architecture](docs/architecture/accounts.md)
- [Accounts API reference](docs/api/accounts.md)
- [ADR 0006 Redis OTP and Notifications](docs/adr/0006-redis-otp-and-notifications.md)
- [ADR 0007 Sessions and recovery](docs/adr/0007-accounts-session-assurance-and-recovery.md)
- [Native development and test setup](docs/engineering/development.md)
- [CI and repository controls](docs/engineering/ci-cd.md)
- [Release candidate guide](docs/engineering/release.md)
- [Contribution guide](CONTRIBUTING.md) and [Security policy](SECURITY.md)

## License

ServiceFlow is licensed under the [MIT License](LICENSE), copyright 2026
Pursite. MIT permits copying, modification, redistribution and commercial use
subject to preserving the required notices. See [Contributors](CONTRIBUTORS.md)
for project authorship.

### PyCharm setup

Select `.venv/bin/python` and mark `backend/` as **Sources Root**. In the
Django run configuration point to `backend/manage.py` and `config.settings`.
Run pytest from the repository root with `SERVICEFLOW_ENV=test`. Pytest
already configures the backend source path. Use port 8001 if port 8000 is
occupied locally.
