
# ServiceFlow — Agent Development Instructions

## Project Context

ServiceFlow is a professional, multi-tenant SaaS platform for appointment booking and personal-service business management.

Current environment:
- Python 3.14
- Django 5.2 LTS
- Django REST Framework
- Native PostgreSQL and Redis for local development
- React + TypeScript + Vite frontend

Architecture: Modular Monolith.

The project is being developed incrementally, with production-quality engineering practices.

## 1. Workflow Rules

- Inspect existing code before proposing or implementing changes.
- Preserve existing project structure unless changes are justified.
- Do not introduce unnecessary abstractions or dependencies.
- Prefer small, independently testable changes.
- Explain important architecture decisions and tradeoffs.
- Follow the approved implementation plan.
- Do not implement unrelated features.

### Git Authorization

Read-only Git inspection is allowed. Git writes require explicit user authorization.
Without that authorization, leave changes unstaged and uncommitted. Do not change
branches, remotes, configuration, or history, and do not merge, rebase, reset,
stash, or force-push.

Git authorization is scoped to the specific branch, files and operations
approved by the owner. Keep the current task's review gates in force.

### Plan Mode

When operating in Plan Mode:
- Do not create, edit, delete, or move files.
- Do not install packages.
- Do not execute migrations.
- Do not modify the database.
- Inspect the project and produce a detailed implementation plan.
- Wait for explicit approval before implementation.

## 2. Architecture Principles

- Use Django 5.2 LTS.
- Follow a modular monolith architecture.
- Keep domain responsibilities clearly separated.
- Keep HTTP-specific behavior in API views.
- Use serializers for input validation and representation.
- Use services for meaningful business operations and transaction boundaries.
- Use selectors when reusable or complex query logic justifies them.
- Enforce important data invariants using PostgreSQL constraints.
- Avoid premature microservices and unnecessary infrastructure.

## 3. Authentication Requirements

Support two authentication paths:

1. Email and password.
2. Verified phone number and OTP.

Both methods must use the same custom User model.

Email-first accounts require an email and password at registration.

Phone-first accounts may initially have no email or usable password.

Use Django's unusable password mechanism for passwordless accounts.

Users without usable passwords require a secure Set Password workflow rather than Change Password.

Profile completion requires:
- First name.
- Last name.
- Verified phone number.

Profile completion must not be confused with Django's is_active field.

Phone numbers must be verified before being assigned as trusted account identifiers.

Permanent email addresses can identify an account for password login. Email ownership must be verified before the address can be used for recovery.

Never automatically merge accounts based on submitted email or phone values.

## 4. Security Requirements

Security is mandatory, not optional.

- Keep SECRET_KEY and other secrets outside source code.
- Use environment variables for sensitive configuration.
- Never commit actual .env files.
- Maintain safe development and production settings.
- Disable DEBUG in production.
- Configure ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS appropriately.
- Use secure HttpOnly session cookies in production.
- Enforce CSRF protection on cookie-authenticated unsafe requests.
- Use HTTPS and secure proxy configuration in production.
- Apply restrictive permissions by default.
- Protect sensitive endpoints with appropriate rate limits.
- Use secure password hashing and Django password validation.
- Never log passwords, OTP values, authentication tokens, or session secrets.
- Do not expose sensitive user information in API errors or logs.
- Prevent account enumeration wherever reasonably possible.
- Make OTP verification resistant to replay and concurrent redemption.
- Use database transactions for security-sensitive state changes.
- Validate all user-controlled data.
- Keep dependencies maintained and compatible.

## 5. API Design

- Use versioned endpoints under /api/v1/.
- Maintain consistent request and response formats.
- Use appropriate HTTP status codes.
- Return structured, safe error responses.
- Clearly distinguish validation, authentication, permission, and conflict errors.
- Document APIs using OpenAPI.
- Ensure frontend-visible error messages are supported by stable backend error codes.

## 6. Testing and Quality

- Use pytest and pytest-django.
- Write tests for successful and rejected operations.
- Test authentication and authorization boundaries.
- Test database constraints and concurrent operations.
- Use real PostgreSQL for database-specific integration tests.
- Use Ruff for linting and formatting.
- Add regression tests for fixed bugs.
- Do not claim tests passed unless they were executed.

## 7. Observability

- Prefer structured logging.
- Use correlation/request IDs where appropriate.
- Avoid sensitive information in logs.
- Plan error monitoring using Sentry.
- Keep audit events separate from diagnostic logs.

## 8. Documentation

Document important decisions and contracts in:

- docs/architecture/
- docs/adr/
- docs/api/
- docs/product/

Keep README.md accurate as the project evolves.

## 9. Communication

- Explain significant technical decisions clearly.
- Identify security risks and architectural tradeoffs.
- Do not silently implement assumptions with major product impact.
- Prefer maintainable, readable, production-oriented code.
- Report changed files, tests performed, and unresolved issues.

## 10. Current Scope

Accounts, Locations, Notifications, and Global Catalog form the backend
foundation. Catalog owns business categories, professions, and global service
templates. Publish its starter data explicitly after applying the reviewed
schema. See the [Catalog architecture](docs/architecture/catalog.md).

Notifications owns provider configuration, adapters, and delivery. Business
apps use its public services, contracts, and selectors. Keep guards in their
owning domains. See the [Notifications architecture](docs/architecture/notifications.md).

Tenants owns onboarding, memberships, staff eligibility, invitations, and business publication. See the [Tenant architecture](docs/architecture/tenants.md) for role and Booking safeguards.

Tenant-owned Catalog services extend the existing Catalog app. Providers own their
offerings and commercial terms. Tenants retains membership and provider eligibility.
See the [Catalog architecture](docs/architecture/catalog.md#tenant-service-catalog).

Scheduling owns calendars and advisory availability. Bookings owns occupancy,
preview holds, appointment changes, and history. Production booking admission
requires enabled, verified Payments deployment. See the [Booking operations guide](docs/engineering/booking-operations.md).

Future work includes Billing and Reviews. Implement each only when explicitly requested.
External mapping is outside the active roadmap.

## Manual schema ownership

The repository owner generates, reviews, and applies local Django migrations
unless they explicitly authorize a specific operation. No database changes or
database-dependent tests are permitted during a model-review checkpoint.
GitHub Actions may apply migrations only to verified disposable CI PostgreSQL
containers. Keep developer, isolated test, CI and production data separate.
See the [CI guide](docs/engineering/ci-cd.md).

## Internationalization

ServiceFlow supports Persian RTL and English LTR. Add both locales for
application copy. Use Django gettext and the existing React namespaces.
Preserve stable API codes and field paths and keep technical diagnostics
in English. Keep user-authored content intact and isolate mixed-direction
values. Use logical CSS properties. Verify resource consistency and both
directions. See [Internationalization](docs/architecture/internationalization.md).

## Geographic data and owner details

Use the pinned Iranian catalog and synthetic test records. Check rights,
target identity, protected references, and backups before any geographic
publication or pruning. Keep coordinate deletion separately authorized.
Never log raw owner identifiers or use real values in tests. See the
[cutover runbook](docs/engineering/iran-locations-cutover.md).

Use the release-bound cleanup command for reviewed geographic pruning. Resume an approved run with its original fingerprint and backup reference. Preserve the geographic revision and protected-reference checks.


Service prices use whole toman and the explicit TOMAN unit. Keep historical
IRR amounts in their original audit representation. Use Iranian mobile
validation at product SMS boundaries and Asia/Tehran for business-local
time. Medical onboarding uses Catalog specialties and the existing owner
and moderator roles. Production medical publication requires separate
approval. See [ADR 0015](docs/adr/0015-iran-market-and-medical-appointments.md).

Wallets owns internal financial accounting and booking eligibility for overdue
compensation. Tenants owns encrypted, manually reviewed payout accounts.
Changes to Wallets must preserve sealed ledger history, PostgreSQL authority,
and provider-independent boundaries. See the
[Wallets operations guide](docs/engineering/wallet-operations.md).

Tickets owns informational user reports, private image attachments, and review history. Platform review uses Accounts grants and purpose-bound support sessions. Django Admin belongs to the configured site owner. The Accounts `createsuperuser` command prints the saved Account ID for explicit [site-owner configuration](docs/engineering/support-authorization.md#configure-the-site-owner). Reports projects existing scoped operational data. Do not connect Tickets to booking or financial operations. See the [Tickets operations guide](docs/engineering/ticket-operations.md).

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.

Backoffice composes explicit owner and support workspaces. Accounts owns
privileged sessions, Tickets owns assignments and in-app acknowledgment,
and Reports owns authoritative projections. See the
[Backoffice architecture](docs/architecture/backoffice.md).

The backend feature roadmap is in [README.md](README.md#backend-feature-freeze).
Owner Backoffice shares the configured Django Admin Account credentials and
uses its own isolated privileged session. Support uses password and email OTP.
