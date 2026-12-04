# Tenant operations

Apply the reviewed Tenant migration before starting its worker integration.
The migration adds Tenant tables and permissions. Existing Notifications
rows and encrypted envelopes retain their schema and metadata. Roll out
the invitation-aware worker before starting tenant delivery maintenance.

## Delivery and media maintenance

Run `python backend/manage.py maintain_tenants --once` every minute in a
supervised service timer, or run the command continuously under supervision.
Keep the existing `dispatch_notifications` process and Celery Notifications
worker when sending is enabled. The tenant command expires invitations,
prepares due encrypted deliveries, observes outcomes, scrubs aged invitation
digests and masks, reclaims expired receipts, and retries media cleanup.
The continuous command sleeps for 30 seconds between bounded passes.
Delivery timing also depends on intent backoff, dispatch, and the worker.
Deploy the updated web, maintenance, and worker processes together so queued
invitation tasks use the approval guard before resuming dispatch.
Monitor intent age, delivery outcomes, and cleanup backlog. Log generic
codes and correlation IDs. Avoid raw phones, payloads, keys, and notes.

Set `TENANT_INVITATION_ORIGIN` to the first-party application origin. In
production use HTTPS. The SMS links to the inbox or sign-up page without a
credential. The provider, broker, notification encryption and dedupe keys,
and dispatcher determine when SMS can be attempted. Keep Accounts phone
ownership keys configured for recipient binding. If SMS is unavailable,
invites persist and verified recipients can act in-app once the business
is approved. Invitations expire seven days after creation. The worker
rechecks approval before recording its durable submission start. Provider
I/O begins outside that transaction. Reapproval lets maintenance replace a
notification cancelled by the approval guard before its first attempt.
Provider acceptance does not prove handset delivery. Resolve uncertain
outcomes through provider reconciliation. Approval cancellations retain
scrubbed terminal metadata for seven days so delayed maintenance can still
verify the previous delivery was never submitted.

Configure `TENANT_MEDIA_ROOT` as a private directory outside static, frontend
build, and public web roots. Keep it writable by the application only and
shared by processes serving or cleaning photos. Back up metadata and storage
together. Set the reverse proxy to enforce the six MiB multipart limit. Files
are uploaded and served through app-controlled paths. The command recovers
abandoned reservations after one hour and retries detached file deletion.
A future object storage adapter must preserve exact generated keys and
provide bounded private I/O and consistent delete behavior.

## Owner-controlled native isolated databases

These steps are for a repository owner with the required PostgreSQL
administrative authorization. The three test targets must be separate from
development. Check the existing cluster, current user, port, database names,
and role ownership before provisioning. If a role or database exists, inspect
it and preserve it. The SQL below assumes each listed test role and database
is absent. Password commands prompt privately. [Native runbook](native-services.md)

```sh
pg_lsclusters
sudo -u postgres psql -X -p 5433 -d postgres
```

```sql
\set ON_ERROR_STOP on
SELECT current_database(), current_user, inet_server_port();
SHOW port;
SHOW password_encryption;
SELECT datname, pg_get_userbyid(datdba) FROM pg_database
WHERE datname IN ('serviceflow', 'serviceflow_test', 'serviceflow_test_security',
                  'serviceflow_test_notifications');
SELECT rolname FROM pg_roles
WHERE rolname IN ('serviceflow_test', 'serviceflow_test_security',
                  'serviceflow_test_notifications');

CREATE ROLE serviceflow_test LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test_security LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test_notifications LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\password serviceflow_test
\password serviceflow_test_security
\password serviceflow_test_notifications

CREATE DATABASE serviceflow_test OWNER serviceflow_test;
CREATE DATABASE serviceflow_test_security OWNER serviceflow_test_security;
CREATE DATABASE serviceflow_test_notifications OWNER serviceflow_test_notifications;
REVOKE CONNECT, TEMPORARY ON DATABASE serviceflow_test, serviceflow_test_security,
  serviceflow_test_notifications FROM PUBLIC;

SELECT r.rolname, has_database_privilege(r.rolname, 'serviceflow', 'CONNECT') AS can_access_development
FROM pg_roles r WHERE r.rolname IN ('serviceflow_test', 'serviceflow_test_security',
                                   'serviceflow_test_notifications');
```

If the last check reports development access, stop. Review public and direct
grants with the database owner before running any suite. Also verify the
native SCRAM loopback rules for each matching database and role. Set the
following for one test target at a time. Confirm actual server identity,
permissions, owner, and consistent migration history before applying
authorized migration operations. A newly provisioned empty test database
requires separate owner authorization for the reviewed baseline migrations.

```sh
unset PGHOSTADDR PGSERVICE
export SERVICEFLOW_ENV=test TEST_DB_HOST=127.0.0.1 TEST_DB_PORT=5433
export TEST_DB_NAME=serviceflow_test TEST_DB_USER=serviceflow_test
read -rsp 'Isolated test database password: ' TEST_DB_PASSWORD
export TEST_DB_PASSWORD
printf '\n'
PGPASSWORD="$TEST_DB_PASSWORD" psql -X -h "$TEST_DB_HOST" -p "$TEST_DB_PORT" \
  -U "$TEST_DB_USER" -d "$TEST_DB_NAME" -c \
  "SELECT current_database(), session_user, current_user, inet_server_addr(), inet_server_port(), has_database_privilege(current_user, 'serviceflow', 'CONNECT');"
.venv/bin/python backend/manage.py migrate --plan
.venv/bin/python backend/manage.py sqlmigrate tenants 0001
.venv/bin/python backend/manage.py migrate tenants 0001 --plan
.venv/bin/python backend/manage.py migrate tenants 0001 --noinput
.venv/bin/python -m pytest -m 'postgresql and not (security_db or notifications_db or bookings_db)'
unset TEST_DB_PASSWORD
```

The targeted migration commands apply only when the baseline is already
present and the plan is Tenant-only. For a fresh isolated target, review the
full plan and, once the owner authorizes the baseline operations, run
`.venv/bin/python backend/manage.py migrate --noinput` instead of the
targeted apply. Then verify `migrate --plan` reports no pending operations.
Repeat the identity and migration steps
with the matching credentials for `serviceflow_test_security` and
`serviceflow_test_notifications`, selecting `pytest -m security_db` and
`pytest -m notifications_db`, respectively. Test databases are never created,
flushed, reset, or migrated by pytest. [Development isolation policy](development.md)

Tenant maintenance and Booking maintenance have separate commands. See the [Booking operations guide](booking-operations.md) for its timer, occupancy expiry, and notice relay.

Ticket attachments use a separate private filesystem root and a dedicated reclamation command. Tenant gallery upload and authorization remain independent. See [Ticket operations](ticket-operations.md).
