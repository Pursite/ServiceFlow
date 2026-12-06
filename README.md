
# ServiceFlow

ServiceFlow is a multi-tenant appointment booking and service management platform in development. The backend uses Django REST Framework. The web frontend uses React and Vite.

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
- Redis and Celery for security and notification delivery

### Frontend
- React, TypeScript, Vite, and React Router
- Vitest and React Testing Library

### Development
- Native PostgreSQL and Redis on Ubuntu
- Git and GitHub
- Pytest
- Ruff
- GitHub Actions ([CI and release preparation](docs/engineering/ci-cd.md))

## Architecture

ServiceFlow follows a modular monolith architecture.

The backend uses Django applications organized by business domains.

Multi-tenancy uses a shared PostgreSQL database and shared schema.

## Project Structure

```text
ServiceFlow/
├── backend/
│   ├── apps/
│   │   ├── accounts/
│   │   ├── backoffice/
│   │   ├── bookings/
│   │   ├── catalog/
│   │   ├── common/
│   │   ├── locations/
│   │   ├── notifications/
│   │   ├── payments/
│   │   ├── reports/
│   │   ├── scheduling/
│   │   ├── tenants/
│   │   ├── tickets/
│   │   └── wallets/
│   ├── config/
│   ├── templates/
│   └── manage.py
├── frontend/
├── .github/
├── scripts/ci/
├── docs/
└── README.md
```

## Development Status

**Status: Authentication SPA, Accounts API, Notifications outbox, Locations, Global Catalog, Tenant onboarding, Scheduling, Bookings, Wallets, Payments, Tickets, Reports, and Backoffice**

Public Accounts workflows use Django sessions, explicit CSRF, Redis-first
OTP, and the PostgreSQL Notifications outbox. Email/password signup and login
open a public session immediately. Users may verify email later in Account
Security to enable Email Recovery. See the [Accounts API contract](docs/api/accounts.md).
Review the full migration plan for each target. External delivery uses
separately approved provider routes. See the [provider runbook](docs/engineering/authentication-delivery.md).

The public Django root route `/` redirects to the localized `/fa/` or `/en/` landing page.
The React SPA serves `/login`, `/signup`, `/forgot-password`,
and `/app`. See the [frontend setup guide](frontend/README.md) for the Vite
server, the Django proxy, and frontend checks.
The [Locations API](docs/api/locations.md) defines country and city lookup and an
optional customer preference. The active Iranian geographic catalog is published
under the [cutover runbook](docs/engineering/iran-locations-cutover.md).
Customers can register, sign in, and use their account without a location.

The [Global Catalog API](docs/api/catalog.md) exposes platform-managed business
categories, professions, and service templates in English and Persian. Apply
the reviewed Catalog schema and use the [initialization runbook](docs/engineering/catalog-initialization.md)
to publish the starter taxonomy. The configured site owner can curate it in Django Admin.

The [Tenant workspace](docs/product/business-onboarding.md) supports business registration, platform review, and team invitations. See the [Tenant operations guide](docs/engineering/tenant-operations.md) for private media, invitation maintenance, and isolated PostgreSQL setup.

The [Tenant Service Catalog](docs/architecture/catalog.md#tenant-service-catalog)
supports provider-owned offers, prices, durations, buffers, and a public
provider-first menu. Prices use whole toman. Owners can override another
active provider's price or duration. See the [provider guide](docs/product/provider-services.md)
and [migration runbook](docs/engineering/tenant-service-catalog.md).

The [Scheduling API](docs/api/scheduling.md) provides private calendars and
advisory appointment times. Review the Scheduling schema and PostgreSQL
`btree_gist` availability before applying it, and enable the existing Redis
Security configuration for schedule writes and availability requests.

The [Bookings API](docs/api/bookings.md) owns preview holds, occupancy,
appointment changes, and participant history. Production booking admission
requires a verified Payments integration. See the [Booking operations guide](docs/engineering/booking-operations.md)
for migrations and maintenance.

The [Notifications architecture](docs/architecture/notifications.md) describes the
encrypted outbox and pinned delivery profiles. See the [provider developer
guide](docs/engineering/notification-provider-adapters.md) for adapter changes.

## Native development on Ubuntu

Use the [native service guide](docs/engineering/native-services.md) to
provision PostgreSQL `16/serviceflow` on port 5433 with database `serviceflow`
and role `armin`, plus independently managed Redis Broker and Security
services. Follow the [development guide](docs/engineering/development.md)
for the Python 3.14 environment, credentials, migration approvals, worker
and dispatcher, synthetic email capture, and isolated tests.

All Django and Celery entry points use `config.settings`. Set `SERVICEFLOW_ENV`
in the process environment to select `development` (the default), `test`, or
`production`. The settings package shares application defaults and keeps
environment-specific configuration separate. Production reads injected
configuration. [Environment selection and local setup](docs/engineering/development.md#settings-and-environment)

Run `make help` to see the development commands. Use `make run` to start
Django on `127.0.0.1:8001`. For a connection refusal
on 5433, inspect the named cluster and run
`pg_isready -h 127.0.0.1 -p 5433`. Use `showmigrations` once the intended
database is reachable.

## Backend verification

Run `make check` for static checks and `make test` for the local unit and
isolated Redis lanes. The [development tooling guide](docs/engineering/development.md#development-tooling)
covers pre-commit setup and manual checks.

The full suite requires all reviewed migrations on dedicated test databases.
Committed Notifications tests use `serviceflow_test_notifications`, Accounts
Security tests use `serviceflow_test_security`, and committed Booking races use
the disposable `serviceflow_test_bookings` target. Use each database's matching
limited role and isolated Redis processes. See the
[test and schema gates](docs/engineering/development.md#postgresql-integration-and-schema-ownership).

The [Locations schema and testing guide](docs/engineering/iran-locations-cutover.md#review-and-publish)
covers forward migrations, isolated PostgreSQL tests, and demonstration data.

Use authenticated, per-instance Redis probes from the
[native service guide](docs/engineering/native-services.md) for connectivity.

## Security

Security is a core project requirement.

The Accounts API uses database-backed sessions, explicit CSRF on unsafe
requests, request validation, Redis-backed OTP and durable rate limits, and
PostgreSQL identity constraints. Public email login accepts permanent email identities.
Username login serves the configured Django Admin site owner. `python backend/manage.py createsuperuser` prints the new Account ID and a `SITE_OWNER_USER_ID` assignment. Use the existing superuser lookup if an eligible account already exists. [Site-owner setup](docs/engineering/support-authorization.md#configure-the-site-owner). Phone-first accounts can remain
passwordless. Recovery requires a previously verified contact. Email edits and
ordinary password changes require the current password.
When a user chooses a new password, send the identical value as
`confirm_password`. The profile's `has_usable_password` flag selects the
Set Password or Change Password flow.

Start at `/api/v1/account/auth/csrf/` and fetch the OpenAPI document at
`/api/v1/schema/`. For registration, phone login, resend, identity changes,
passwords, and session handling, follow the
[Accounts API reference](docs/api/accounts.md).
Email signup and login use passwords. Phone OTP supports login and phone-first
signup. Email OTP supports optional ownership verification and password recovery.

Secrets and credentials must never be committed to version control.

## Documentation

- [Accounts and Notifications architecture](docs/architecture/accounts.md)
- [Accounts API reference](docs/api/accounts.md)
- [Global Catalog architecture](docs/architecture/catalog.md)
- [Global Catalog API](docs/api/catalog.md) and [initialization runbook](docs/engineering/catalog-initialization.md)
- [Locations architecture and seed data](docs/architecture/locations.md)
- [Locations API and signup integration](docs/api/locations.md)
- [ADR 0006 Redis OTP and Notifications](docs/adr/0006-redis-otp-and-notifications.md)
- [ADR 0007 Sessions and recovery](docs/adr/0007-accounts-session-assurance-and-recovery.md)
- [ADR 0008 Password-first authentication](docs/adr/0008-password-first-authentication.md)
- [ADR 0009 Global Catalog](docs/adr/0009-global-catalog.md)
- [Bookings architecture](docs/architecture/bookings.md) and [maintenance and recovery](docs/engineering/booking-operations.md)
- [Native development and test setup](docs/engineering/development.md)
- [CI and repository controls](docs/engineering/ci-cd.md)
- [Release candidate guide](docs/engineering/release.md)
- [Contribution guide](CONTRIBUTING.md) and [Security policy](SECURITY.md)

## Public landing

Django renders the Persian and English landing pages at `/fa/` and `/en/`.
See the [landing runbook](docs/engineering/landing-page.md) for local preview,
demo fixtures, and deployment routing.

## License

ServiceFlow is licensed under the [MIT License](LICENSE), copyright 2026
Pursite. MIT permits copying, modification, redistribution and commercial use
subject to preserving the required notices. See [Contributors](CONTRIBUTORS.md)
for project authorship.

### PyCharm setup

Select `.venv/bin/python` and mark `backend/` as **Sources Root**. In the
Django run configuration point to `backend/manage.py` and `config.settings`.
Run pytest from the repository root with `SERVICEFLOW_ENV=test`. Pytest
already configures the backend source path. Set the Django run configuration
to `127.0.0.1:8001` to match the examples.

## Internationalization

The website and SPA support Persian RTL and English LTR. Persian is the
default web language. See the
[internationalization guide](docs/architecture/internationalization.md) for the
language contract, build tools, and translation workflow.


Iranian geographic data and private owner-details collection each have an
explicit deployment gate. See the [cutover runbook](docs/engineering/iran-locations-cutover.md)
and [owner-details operations](docs/engineering/owner-identity.md).

The [Bookings API](docs/api/bookings.md) adds preview holds, appointment history,
and bilateral appointment changes. Live reservation admission remains gated
until the verified Payments deployment is explicitly enabled.

Wallets provides the PostgreSQL ledger, tenant financial eligibility,
compensation settlement foundation and masked payout review. See
[Wallets architecture](docs/architecture/wallets.md) and
[Wallet operations](docs/engineering/wallet-operations.md).

Payments supports verified wallet funding and Booking payment application. Production
activation requires separate approval. See [Payment operations](docs/engineering/payment-operations.md).

Tickets lets eligible authenticated users submit and track private support reports. Authorized support uses the scoped support API for review and conversation. Django Admin belongs to the configured site owner. Tickets is informational and does not change bookings, business eligibility, or financial records. See the [Reports architecture](docs/architecture/reports.md), the [support authorization guide](docs/engineering/support-authorization.md), and the [Tickets architecture](docs/architecture/tickets.md) and [operations](docs/engineering/ticket-operations.md).

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.

## Backoffice

The [Backoffice workspace](docs/architecture/backoffice.md) serves the
configured site owner and platform support at `/backoffice/`. Owner activation follows the
[owner authentication runbook](docs/engineering/owner-authentication.md).
Existing Django Admin access remains configured-owner-only.

## Frontend workspaces

ServiceFlow provides customer booking, business operations, and role-specific
Backoffice workspaces in Persian and English. The public marketing pages are
server-rendered. See the [frontend guide](frontend/README.md) for the layouts,
shared design system, local startup, and browser verification.

## Backend feature freeze

The current feature phase covers Accounts and Authentication, Locations,
Tenants and Memberships, Catalog and Staff Services, Notifications,
Scheduling and Availability, Bookings, Wallets Foundation, Payments Foundation,
Tickets and Conversations, Reports and Analytics, Platform Support
Authorization, and Backoffice Foundation. Final Backend Hardening closes
this phase after verification and review.

1. Frontend and UX Finalization
2. Comprehensive Code Review and Developer Learning
3. Production Infrastructure
4. Production Security and Release

Production review includes stronger privileged-access controls, operational
security and live payment prerequisites. Withdrawal and bank settlement
development remains deferred pending explicit developer approval.
