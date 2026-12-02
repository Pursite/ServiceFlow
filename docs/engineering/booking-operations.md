# Booking operations

Bookings owns preview holds, occupancy, bilateral changes, and appointment
history. Scheduling answers advisory availability. Payments and settlement
require a separately approved integration. Production rejects preview holds
in both configuration and the Booking command.

## Configuration and preview

Use the repository's existing settings entry point and PostgreSQL, Redis
Security, and Notifications Broker configuration. Keep the two Redis workloads
separate. Use the existing dispatcher and Celery Notifications worker when
external delivery is configured. The dispatcher and timer have independent
responsibilities.

Set `BOOKINGS_PREVIEW_HOLDS=true` only in development or an isolated test
environment. A preview uses a full verified public account with a completed
profile. It creates a hold, never charges money, and offers a release action.
The hold lasts at most ten minutes and can end earlier at provider preparation.
Use test-only verified receipt fixtures for confirmed appointment testing.

## Migration and database roles

Verify the exact target, PostgreSQL version, database identity, role, applied
migration leaves, and `btree_gist`. Review the SQL from `sqlmigrate` for Bookings
0004 and Tenants 0008. Take a current private custom-format backup, record its
checksum, and verify a full restore into an authorized disposable target.
Test fresh migrations and apply the reviewed migrations to the restored copy.
Check existing record counts, migration drift, composite foreign keys, exclusion
constraints, and active history triggers. Grant test roles no access to the
development database.

Both migrations take bounded table locks and validate historical rows before
enforcing the new relationship rules. A failed preflight reports aggregate
counts and aborts its migration. Obtain separate approval for repair, retention,
or recovery. Preserve the affected data and evidence while investigating.
Prefer a compatible application rollback or forward schema repair. Reversing
the guards reopens the corresponding integrity gaps.

Use a separately authorized migration owner and a restricted runtime role.
Grant the runtime role `SELECT` and `INSERT` on BookingEvent. Deny it
`UPDATE`, `DELETE`, `TRUNCATE`, ownership, and DDL privileges on the audit tables.
Review inherited grants as well as direct grants. Database administrators own
privileged backup, recovery, and retention. Use conventional full PostgreSQL
restore into a fresh verified target and verify post-data trigger installation.
Run committed Booking tests in `serviceflow_test_bookings` and dispose of the
test-owned database through the approved infrastructure.

## Maintenance and delivery

For a single bounded run from the project root, use the approved environment
and virtual environment:

```sh
python backend/manage.py maintain_bookings --limit 100
```

The limit applies separately to expired holds, expired requests, and due notices.
The command records a JSON summary with counts, duration, oldest due age, and
retained failed or uncertain delivery counts. It reports unsuccessful work to
the service manager. Rerun after resolving a systemic failure, using bounded
batches to catch up. Live capacity and quota checks already disregard expired
holds, and booking commands use PostgreSQL time after acquiring their locks.

For a reviewed systemd deployment, use the templates in
[`scripts/ops`](../../scripts/ops). The unit assumes a `serviceflow` service
account, its application virtual environment under `/opt/serviceflow/current`,
and a private environment file at `/etc/serviceflow/application.env`. Adapt
these paths in the reviewed deployment package. The timer runs every minute and
catches up one tick after an outage. Verify with `systemd-analyze verify`, then
have the deployment owner install and activate the timer. Monitor the unit
journal and last successful run. Alert after three missed or failed runs, or
when due work stays over five minutes old.

Keep `dispatch_notifications` and the existing Notifications worker running to
process durable relayed notices. Diagnose due work, worker leases, and broker
health before replaying anything. An uncertain or started submission stays on
the existing provider outcome path. A queued SMS can use a verified email
replacement only when the old SMS has zero recorded attempts, has never begun
submission, and its route remains unavailable while locked. Keep notice
content neutral, with only the authenticated appointment link.

For supported Iranian mobile routes, SMS is preferred. The current Twilio
adapter excludes Iran. Use verified email when configured and preserve in-app
history for every eligible participant. A future Iranian route requires separate
owner approval of coverage, transactional templates, sender, credentials,
dedupe and submission semantics, and staging verification. See
[delivery configuration](authentication-delivery.md).

## Payments handoff

The internal receipt seam requires a verified matching booking, TOMAN amount,
accepted total, and deposit policy. Unsafe or late receipts create at most one
durable reconciliation result per reference without restoring occupancy.
Booking cancellation events record obligations for later processing. Wallet
credits, allocation, refunds, settlement, compensation funding, and
rescheduling deposit policy require future Payments design. Elapsed bookings
remain in history without an attendance or fulfillment result.

Resolve queued SMS through its recorded provider profile. See the [provider switching guide](notification-provider-adapters.md) for retained routes and legacy pins. A default provider change does not replace an existing delivery.
