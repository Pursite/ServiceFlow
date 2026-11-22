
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

### Frontend
- React
- Vite

### Development
- Native PostgreSQL and Redis on Ubuntu
- Git and GitHub
- Pytest
- Ruff
- GitHub Actions (planned)

## Architecture

ServiceFlow follows a modular monolith architecture.

The backend uses Django applications organized by business domains.

Multi-tenancy will initially use a shared PostgreSQL database and shared schema.

## Project Structure

```text
ServiceFlow/
├── backend/
│   ├── apps/
│   │   └── accounts/
│   ├── config/
│   └── manage.py
├── frontend/
├── docs/
└── README.md
```

## Development Status

**Status: Accounts foundation**

The repository includes PostgreSQL models and the initial migration, Django
security settings, a Celery bootstrap, local delivery adapters, and message
templates. The public authentication API, outbox dispatcher, delivery tasks,
and real provider configuration are future work.

## Native development on Ubuntu

1. Use Python 3.14.10 in `.venv` and install the pinned packages with
   `python -m pip install -r requirements-dev.txt`. The project uses Django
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
   test schema separately with `SERVICEFLOW_ENV=test python backend/manage.py migrate`.
   The pytest runner assumes both database provisioning and test migrations
   are handled explicitly. See the [native service and test instructions](docs/architecture/accounts.md#native-postgresql-and-redis).
5. Start Django and the worker in separate terminals with the virtual
   environment active, from the repository root:

   ```sh
   python backend/manage.py runserver
   PYTHONPATH=backend celery -A config.celery:app worker --loglevel WARNING
   ```

   The dispatcher command will be `python backend/manage.py dispatch_auth_deliveries`
   once implemented. The worker bootstrap can connect to the broker at this
   checkpoint. Authentication deliveries become available when the dispatcher
   and tasks are implemented.
6. For local email capture, create a private directory with
   `install -d -m 700 .local/mail` and start the worker with `umask 077`.
   Inspect synthetic mail in `.local/mail/` and remove it when finished.
   Development SMS uses the fake adapter.

Redis service operations use Ubuntu's service manager. Inspect with
`systemctl status redis-server` and `redis-cli -h 127.0.0.1 -p 6379 PING`.
An administrator can use `sudo systemctl start redis-server`,
`sudo systemctl stop redis-server`, or `sudo systemctl restart redis-server`
when authorized. On shared hosts, coordinate restarts with other users of Redis.

## Security

Security is a core project requirement.

The application will use secure session management, CSRF protection, validated user input, OTP rate limiting, database constraints, and environment-based configuration.

Secrets and credentials must never be committed to version control.

## Documentation

Architecture decisions, API contracts, database diagrams, and development instructions will be maintained in the `docs/` directory.

## License

No license has been selected yet.
