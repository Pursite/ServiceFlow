# Accounts foundation and native development

Accounts is a global domain in the modular monolith. Future business domains
will own tenant membership and enforce tenant-scoped access. Authentication
will use one Django user model, PostgreSQL-backed sessions, explicit CSRF
protection on anonymous state-changing routes, and a PostgreSQL outbox for
Celery delivery. Redis is the broker.

Notifications owns transport, bilingual rendering, encrypted outbox,
dispatcher, and worker. Accounts services own eligibility and mutations.
The public API enforces CSRF on every unsafe route and verifies a full public
assurance marker on protected routes. The admin user view is read-only for
active superusers. Staff are provisioned through Django's management command.

See the [API contract](../api/accounts.md) and [ADR 0007](../adr/0007-accounts-session-assurance-and-recovery.md)
for anonymous registration, reclaim, and trusted-contact password recovery.
Accounts migration 0003 expands receipt purposes without changing legacy SQL
OTP constraints. Its application is separately approved per database.

## Redis Security schema review

The superuser command now provisions staff by username and password. It does
not request an email. Public account provisioning follows the existing verified
identity and password rules.

The Redis-first runtime is disabled by default. Migration 0002 adds the
four runtime models below. Migration 0003 widens only the receipt purpose
constraint for email and phone recovery. Inspect each database's migration
history and obtain separate owner approval for schema application.

| Model | Fields and constraints |
| --- | --- |
| `SecurityRuntimeState` | `id` is a positive small integer PK with default 1. `epoch` is a nullable UUID, `redis_run_id` is a 40-character field, and `activated_at` is a nullable timestamp. `accounts_security_singleton_ck` permits only one row. `accounts_security_epoch_state_ck` requires all readiness fields to be absent or a full valid epoch, run ID, and timestamp. |
| `SecurityAdmission` | UUID PK `id`, UUID `epoch`, `operation` (max 16), `admitted_at`, `expires_at`, and JSON `dimensions` containing keyed identifiers. `accounts_admission_operation_ck` limits operation types and `accounts_admission_window_ck` enforces timestamp order. `acct_admission_expiry_idx` supports replay and pruning. |
| `OtpRedemptionReceipt` | UUID PK `challenge_id`, `purpose` (max 24), optional `user` FK with SET NULL, and `recorded_at` defaulting to now. `accounts_receipt_purpose_ck` limits purpose and `acct_receipt_recorded_idx` supports retention. There is no FK to Redis. |
| `PhoneOwnershipRevision` | `phone_digest` is a 64-character PK and `revision` is a positive bigint defaulting to 1. `accounts_phone_revision_ck` enforces digest format and a positive stored revision. A missing row represents snapshot revision zero. |

See [ADR 0006](../adr/0006-redis-otp-and-notifications.md) for the restart protocol
and cross-store boundaries. Isolated Redis script tests need no PostgreSQL
schema expansion. Real journal recovery and receipt tests require the reviewed
schema on the dedicated test database.

## Schema inventory

The inventory below names application fields. Django adds ordinary indexes for
foreign keys and uniqueness. `null` is SQL NULL. Timestamp defaults use the
application clock with timezone support.

| Model | Fields and defaults |
| --- | --- |
| `User` | Django `AbstractUser` fields: `id` (BigAutoField), `username` (unique, max 150), `password` (max 128), nullable `last_login`, `first_name` and `last_name` (max 150, may be blank), `is_staff` and `is_superuser` (false), `is_active` (true), `date_joined` (now), `groups`, and `user_permissions`. Accounts fields: `email` (max 254, nullable), nullable `email_verified_at` and `email_confirmation_expires_at`, `phone_number` (max 16, nullable), nullable `phone_verified_at`, `security_version` (positive bigint, 1), and nullable `retired_at`. |
| `OTPChallenge` | `id` (UUID4), `channel` (5), `purpose` (24), `destination_digest` and `session_digest` (64 each), nullable `user`, `security_version`, and `reservation_expires_at`, `proof_purpose` (16, blank by default), nullable `destination_ciphertext`, `destination_nonce` (12), and `destination_key_id` (32), `code_digest` (64), `code_key_id` (32), `created_at` (now), `expires_at`, nullable `resend_deadline_at`, `attempts` (0), `max_attempts` (5), `state` (12, open), and nullable `closed_at`. |
| `ReauthenticationProof` | `id` (BigAutoField), unique `digest` (64), required `user`, `session_digest` (64), `security_version`, `purpose` (16), `created_at` (now), `expires_at`, and nullable `consumed_at`. |
| `RateLimitBucket` | `id` (BigAutoField), `scope` (40), `key_digest` (64), `window_start`, `counter` (nonnegative integer, 0), and `expires_at`. |
| `AuthenticationDelivery` | `id` (UUID4), nullable `challenge` and `user`, `kind` (16), `channel` (5), `template` (48), nullable `payload_ciphertext`, `payload_nonce` (12), and `payload_key_id` (32), `state` (12, queued), `attempt_count` (0), `provider_route` (48, blank), `provider_idempotent` (false), nullable `idempotency_expires_at`, `created_at` and `next_attempt_at` (now), `expires_at`, nullable UUIDs `dispatch_token` and `worker_claim_token`, nullable timestamps `dispatch_lease_until`, `worker_lease_until`, `send_started_at`, and `finished_at`, and `outcome_code` (40, blank). |
| `SecurityAuditEvent` | `id` (BigAutoField), `event` (48), `outcome` (32), `created_at` (now), nullable UUID `request_id`, nullable `user`, and `purpose` (32, blank). |

### Relationships

- `User.groups` and `User.user_permissions` retain Django many-to-many relations.
- `OTPChallenge.user` (optional) and `ReauthenticationProof.user` (required)
  reference `accounts.User` with CASCADE.
- `AuthenticationDelivery.challenge` is an optional one-to-one OTP relationship
  with CASCADE. A security notice has no challenge.
- `AuthenticationDelivery.user` and `SecurityAuditEvent.user` reference
  `accounts.User` optionally with SET NULL. A deleted user does not erase the
  safe audit or notice metadata.

### Uniqueness, checks, and indexes

| Model | Named schema rules |
| --- | --- |
| `User` | `accounts_user_email_ci_uniq` on lowercase non-null email; `accounts_user_phone_uniq` on non-null phone. `accounts_user_email_state_ck` pairs canonical email with verification or pending reservation; `accounts_user_phone_state_ck` pairs E.164 with verification. `accounts_user_identity_state_ck` permits an active identity state, a staff account, or an identity-free retired public row. `accounts_user_superuser_staff_ck` requires staff status for superusers. `accounts_user_security_version_ck` requires a positive version. |
| `OTPChallenge` | `accounts_otp_open_scope_uniq` allows one open row per purpose, destination digest, and session digest. Checks: `accounts_otp_digest_format_ck` requires lowercase hex digests; `accounts_otp_channel_purpose_ck` constrains purpose to channel; `accounts_otp_user_binding_ck` pairs user and positive version for user-bound purposes; `accounts_otp_reservation_ck` requires reservation binding and bounded expiry for initial confirmation and reclaim; `accounts_otp_proof_purpose_ck` requires a proof purpose for reauthentication; `accounts_otp_attempts_ck` constrains open and exhausted attempt counts; `accounts_otp_timestamps_ck` checks expiry and closing order; `accounts_otp_resend_deadline_ck` requires the bounded deadline for identity changes; `accounts_otp_lifecycle_ck` pairs opening, closing, and encrypted destination state. Indexes: `acct_otp_expiry_idx`, partial `acct_otp_open_destination_idx`. |
| `ReauthenticationProof` | Unique digest. `accounts_proof_digest_format_ck` requires lowercase hex digests. `accounts_proof_bounds_ck` constrains purpose, security version, expiry and consumption order. Index: `acct_proof_expiry_idx`. |
| `RateLimitBucket` | `accounts_rate_bucket_uniq` on scope, identifier digest, and window start. `accounts_rate_window_ck` requires expiry after the window begins. `accounts_rate_digest_format_ck` requires a lowercase hex digest. Index: `acct_rate_expiry_idx`. |
| `AuthenticationDelivery` | Unique nullable challenge through one-to-one mapping. Checks: `accounts_delivery_kind_ck` pairs OTP with its challenge and validates the channel; `accounts_delivery_lifecycle_ck` requires live ciphertext or a scrubbed terminal outcome; `accounts_delivery_lease_ck` pairs lease timestamps and claim tokens with the permitted phases; `accounts_delivery_send_ck` constrains send-started state, route, and attempt count; `accounts_delivery_idempotency_ck` requires a bounded guarantee when the route is idempotent; `accounts_delivery_timestamps_ck` checks expiry and finish order. Indexes: partial `acct_delivery_due_idx`, partial `acct_delivery_lease_idx`, `acct_delivery_expiry_idx`. |
| `SecurityAuditEvent` | Index: `acct_audit_created_idx`. Record only safe event codes and identifiers. |

The manager and Accounts services own semantic validation beyond the
SQL checks. This includes email IDNA normalization, phone parsing, password
validation, matching delivery and challenge channels, expiry against the
current clock, valid state transitions, and proving control of an identifier.
Profile completeness uses trimmed names and a verified phone. Administrative
enablement remains independent. The Django session auth hash includes the
account security version and retirement state. Public endpoints enforce full session assurance through explicit API permissions.

## Local configuration and providers

Set `SERVICEFLOW_ENV` in the process environment for test or production.
Development reads a repository-root `.env`, with process variables taking
precedence. Test settings load only `SECRET_KEY` and `TEST_DB_*` from that file.
Production uses injected environment settings. Generate independent 32-byte random keys for the OTP HMAC, delivery
AEAD, and rate limits. Encode them with base64; the two versioned keyrings are
JSON objects mapping key IDs to encoded keys. Set the corresponding active key
IDs. Generate a separate Django secret and database password. For local file
email, set a private capture directory, launch the worker with `umask 077`, use
synthetic recipients, and remove the messages after inspection.

Unit tests use Django locmem email. Development uses Django's file backend.
Development and test settings reject SMTP and real SMS provider selection.
Production delivery is opt-in. Enabled email requires compliant SMTP settings,
TLS, and a sender. SMS stays disabled in production until a real provider is
registered. Secrets belong in the environment, and example values are placeholders.

Application-owned templates support English and Persian SMS and English and
Persian multipart email. SMS rendering supplies a destination, a delivery UUID,
a safe template/locale label, and exactly one body representation: rendered
Unicode text or an approved provider template ID with allowlisted variables.
Provider approval must preserve the intended content and language. An adapter
that requires provider approval must reject unmapped templates. It cannot fall
back to sending arbitrary text. Real provider selection must verify template
approval, locale and sender support, timeouts, classified outcomes, and
whether idempotency is guaranteed across the retry window.

Persian SMS uses Unicode and may split into multiple billable segments. Typical
limits are 70 Unicode code units for a single segment and 67 per concatenated
segment, compared with 160 and 153 for GSM-7. Confirm the real provider's
counting and billing before launch. Review longer translations and branding
against the SMS spend cap.

## Original delivery foundation and planned public identity rules

- The initial migration has a PostgreSQL challenge table. The upcoming runtime
  instead prepares OTPs in Redis and activates them after a committed encrypted
  Notifications outbox row. Celery receives a delivery UUID only. Queue
  acceptance does not imply provider acceptance.
- Persist send-started before calling a provider, with a current claim token.
  An expired pre-send claim is safe to recover. A send-started lease expiry is
  uncertain. Retry only with positive evidence of pre-acceptance failure or a
  verified provider idempotency guarantee. Ordinary SMTP provides no such
  guarantee. Persist the provider route and guarantee deadline before sending.
  Scrub delivery payloads on terminal outcomes. Expired OTPs do not send.
- Authenticated identity resends preserve the original proof scope and deadline.
  Where needed the caller resubmits the destination and proves it matches the
  keyed binding. The live Redis challenge stores no raw destination.
- Initial email signup creates a provisional account with a 24-hour reservation.
  Correct unverified email/password login allows only restricted onboarding.
  Phone-first signup creates an account after verified OTP. Account reclaim
  requires mailbox proof and creates a clean account. It cannot inherit a prior
  account's profile or verified phone. Trusted identity changes and password
  operations require the approved session assurance and dedicated proof.

## Notifications outbox

`enqueue_notification` writes the sealed delivery using the current PostgreSQL
transaction. The dispatcher leases committed due rows with SKIP LOCKED and
publishes only the delivery UUID to the dedicated broker. The worker claims the
row, authenticates the envelope, checks any Accounts guard, and commits a
provider-attempt start before I/O. PostgreSQL rows and leases remain the
durability mechanism during worker or broker outages.

Optional UUID dedupe keys are bound to a versioned HMAC of the canonical
recipient, exact rendered message, route, locale, references and deadline.
`NotificationDedupe` survives delivery cleanup. A mismatch raises a safe
conflict. The fingerprint keyring is separate from the AES-GCM envelope keyring.
During rotation, keep old keys referenced by dedupe records available for
verification. A missing fingerprint key rejects the replay safely.

A missing envelope key defers with a rate-limited operational alert and leaves
ciphertext intact until expiry. A malformed or unauthentic envelope is terminal
and scrubbed. Neither creates a provider attempt. Accepted, failed, unknown,
cancelled, and expired deliveries all scrub their encrypted payloads. Safe
terminal transport metadata is retained for 24 hours. Legacy and dedupe history
are excluded from automatic deletion.

Provider attempts record a durable start. A pre-start lease can be reclaimed.
A post-start timeout is uncertain, and a non-idempotent route must not retry
that submission. Definite transient rejections can retry with jitter for at
most three attempts. An uncertain send can retry only with the same payload,
route, delivery UUID, and an unexpired provider idempotency guarantee.

The internal Accounts handoff requires a committed rate permit and the
caller's identity transaction. Redis preparation binds to the notification
UUID before the encrypted outbox insert. Activation happens after commit or
through the worker guard. The guard rechecks the current epoch, canonical
destination, ownership revision, and relevant user and reservation state.
It defers on Security unavailability and cancels an obsolete challenge.
Resends require a still-active predecessor with identical context, same
authorization deadline, and a new code and delivery UUID. Activation also
requires the predecessor to remain current and eligible. Anonymous flows
can reissue expired codes while authorized. A rolled-back
delivery cannot be activated through the worker.

### Schema review and historical import

Notifications 0001 defines `NotificationDelivery`, `NotificationDedupe`,
and `DeliveryAttempt`. Notifications 0002 imports terminal legacy history
and depends on Notifications 0001 and Accounts
`0002_phoneownershiprevision_securityadmission_and_more`.
Preserve historical migrations byte for byte.

Use historical models and a PostgreSQL SHARE lock on the legacy delivery
table during the approved import. Only read allowlisted metadata columns.
Preserve UUIDs, original creation/expiry timestamps, meaningful channel and
template identifiers, and the old challenge UUID as an opaque correlation
where present. Unknown historical locale is `und`, valid only on a terminal
legacy row. Map queued/claimed deliveries without any attempts to cancelled.
Map nonterminal rows with a possible submission to unknown. Keep known
terminal states. Record historical attempt counts separately and create an
attempt entry only for a known start. Leave unknown completion timestamps
blank. Import without ciphertext, guard, or leases. A repeated matching row
is a no-op. Abort on collisions or reconciliation errors. Keep original
detached history and all legacy tables until a separate retirement review.

The test harness checks each target's migration history and limited role.
It never creates, migrates, flushes, or drops a database. The current graph
requires Accounts 0003 and Notifications 0002 before the integration suite runs.

## Native PostgreSQL and Redis

Use the installed Ubuntu services and keep both on loopback. The current
development targets on this host are PostgreSQL 16 at `127.0.0.1:5433`
and Redis 7 at `127.0.0.1:6379`. The ServiceFlow PostgreSQL cluster uses the
already installed server binaries. It is owned by the local Ubuntu user and
lives under the ignored `.local/postgres/` directory. The existing system
cluster on port 5432 remains independent. `.env.example` uses the usual system
PostgreSQL port 5432. Use 5433 for both database ports with this local cluster.
Redis database 14 separates the development broker's keys from other local
workloads within the same service. Keep Redis in protected mode with a
`noeviction` policy.

For a newly provisioned host, an authorized PostgreSQL administrator can use
`sudo -u postgres psql -X -p 5432 -d postgres` and inspect existing roles,
databases, and ownership before provisioning. Run the following only for
absent roles and databases. Enter the corresponding `.env` password at each
`\password` prompt. Keep passwords out of SQL scripts, command arguments, and
shell history.

```sql
CREATE ROLE serviceflow LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\password serviceflow
CREATE ROLE serviceflow_test LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\password serviceflow_test
CREATE DATABASE serviceflow OWNER serviceflow;
CREATE DATABASE serviceflow_test OWNER serviceflow_test;
REVOKE CONNECT, TEMPORARY ON DATABASE serviceflow FROM PUBLIC;
REVOKE CONNECT, TEMPORARY ON DATABASE serviceflow_test FROM PUBLIC;
```

For the existing user-owned cluster on this host, run these commands from the
repository root. The local Unix socket is in a private directory. Django uses
TCP loopback and its dedicated password-authenticated roles.

```sh
pg_native_bin=/usr/lib/postgresql/16/bin
"$pg_native_bin/pg_ctl" -D "$PWD/.local/postgres/data" status
"$pg_native_bin/pg_ctl" -D "$PWD/.local/postgres/data" \
  -l "$PWD/.local/postgres/server.log" \
  -o "-h 127.0.0.1 -p 5433 -k $PWD/.local/postgres/socket" -w start
pg_isready -h 127.0.0.1 -p 5433
"$pg_native_bin/pg_ctl" -D "$PWD/.local/postgres/data" -m fast -w stop
```

For an administrator-provisioned system cluster, inspect it with
`pg_lsclusters` and use its reported port. Inspect Redis with `systemctl status redis-server` and
`redis-cli -h 127.0.0.1 -p 6379 PING`. Redis start, stop, and restart use
`sudo systemctl start redis-server`, `sudo systemctl stop redis-server`,
and `sudo systemctl restart redis-server` with administrator approval.
Review the listening addresses with `ss -ltn` after any service change.

## Schema and tests

Review the migration and models first. Only an authorized operator applies
schema. See the [developer test targets](../engineering/development.md#postgresql-integration-and-schema-ownership) and
[CI provisioning](../engineering/ci-cd.md#isolation-and-troubleshooting). Keep development and test migrations separate and verify that both
Django settings and the live PostgreSQL connection point to the intended role
and database.

From the repository root, with the virtual environment active:

```sh
python backend/manage.py check
python backend/manage.py makemigrations --check --dry-run
python backend/manage.py migrate --plan
SERVICEFLOW_ENV=test python backend/manage.py migrate --plan
SERVICEFLOW_ENV=test python -m pytest -m 'not postgresql'
ruff check .
ruff format --check .
```

The test suite uses the native, explicitly migrated test database. Its fixture
verifies the target database, limited role, lack of access to the development
database, and migration state. It does not create, migrate, flush, or drop
databases. Integration writes are rolled back. The concurrent ownership test
uses two independent PostgreSQL connections and rolls back both writes.
Use `SERVICEFLOW_ENV=test python -m pytest -m 'not postgresql'` to run the
settings, rendering, and adapter tests without a database connection.

Expected coverage includes normalization, persistence and passwordless users,
email and phone constraints, OTP and delivery state constraints, proof and
rate-limit bounds, audit relationships, and concurrent verified-phone claims.
Delivery tests forbid network connections and cover Persian and English
messages, multipart email, safe local capture, and provider failure
classification. Notification integration tests require their separately reviewed schema.
Database-free HTTP checks exercise CSRF and request validation. Integration tests for committed API
flows require the reviewed schema on the isolated Security test target. Broker connectivity can be
checked with Redis `PING` and the configured Celery transport.

### Public API operations

Use the existing Security and dispatch flags only with separately provisioned
native Redis Security and Celery Broker instances. Keep ordinary cache failure
out of the authentication path. At ingress, rate-limit CSRF and session reads
to 60 requests per minute per client address and profile writes to 30 per
minute per session. The application uses the peer address and never trusts a
client-supplied forwarded address. Run
`python backend/manage.py prune_expired_email_reservations --limit 100`
for bounded housekeeping once the target schema is approved.

### Authentication and consistency

The custom Django backend restricts username authentication to active,
non-retired staff. Public email login requires verified ownership and a
usable password. Public permissions also require the full assurance marker
created by the Accounts session service. Django validates its session hash
against the password, security version, and retirement state. An
administrative status change should advance the security version when a
previously issued session must remain revoked after re-enable.

Anonymous flow writes lock the database session row, merge updates for
distinct purposes, and reject stale writes for the same purpose. The session
row and the outbox commit independently. If flow persistence fails after
queueing, the initiating browser cannot use that challenge and may need to
restart or reclaim. Public initiation checks provider and key configuration
before looking up the account to avoid an availability-based existence signal.

PostgreSQL locks email ownership or phone revisions before final checks.
Redis atomically consumes the code. The database commits the receipt alongside
the user mutation. A failure after Redis consumption burns the code. An
ambiguous SQL commit cannot establish a session. Separate recovery purposes
bind each reset to its channel and verified identity; contact changes also
require a session-bound, purpose-bound one-time proof.

The application enforces durable limits on password, OTP, and sensitive
actions. Bootstrap/session read limits and profile-write limits are ingress
deployment requirements. Raw passwords, OTPs, session values, CSRF tokens,
and notification payloads should be excluded from request and error collection.
