# Dedicated native Ubuntu services

ServiceFlow's development topology is PostgreSQL `16/serviceflow` on
`127.0.0.1:5433`, Redis Broker on 6379, Redis Security on 6381, and an optional
Cache on 6382. Docker is used by hosted CI only. Fresh machines need Python
3.14, the PostgreSQL 16 and `postgresql-common` packages, and Ubuntu's
`redis-server` and `redis-tools` packages.

## Existing development topology

| Workload | Local endpoint | Unit | Starts at boot |
| --- | --- | --- | --- |
| PostgreSQL 16 | `127.0.0.1:5433` | `postgresql@16-serviceflow.service` | Yes |
| Celery Broker | `127.0.0.1:6379` | `redis-server.service` | Yes |
| Redis Security | `127.0.0.1:6381` | `serviceflow-redis@security.service` | Yes |
| Optional Redis Cache | `127.0.0.1:6382` | `serviceflow-redis@cache.service` when provisioned | Optional |

PostgreSQL uses database `serviceflow` with the `armin` database login and
SCRAM-SHA-256. The packaged Broker and dedicated Security service have
independent processes, ACL configuration, and state paths. Check the existing
units and listeners before using the provisioning instructions. Keep any
other PostgreSQL clusters and Redis consumers outside this setup.

```sh
pg_lsclusters
systemctl is-active postgresql@16-serviceflow.service redis-server.service serviceflow-redis@security.service
systemctl is-enabled postgresql@16-serviceflow.service redis-server.service serviceflow-redis@security.service
ss -lntH 'sport = :5433 or sport = :6379 or sport = :6381 or sport = :6382'
```

## Provision PostgreSQL 16

Verify 5433 and both dedicated paths are free. As an authorized administrator,
create the cluster and install the scoped HBA before starting it.

```sh
sudo pg_createcluster --port=5433 --datadir=/var/lib/postgresql/16/serviceflow \
  --start-conf=auto 16 serviceflow -- --auth-local=peer --auth-host=scram-sha-256
sudoedit /etc/postgresql/16/serviceflow/postgresql.conf
```

Set the existing assignment in the editor to `listen_addresses = '127.0.0.1'`.
PostgreSQL treats the address as a string. Validate the effective value
before starting the cluster. If your local development role differs from the
example, edit only the development database's HBA rule after installing it.
Keep the dedicated test-role rules intact.

```sh
sudo -u postgres /usr/lib/postgresql/16/bin/postgres \
  -D /var/lib/postgresql/16/serviceflow \
  -c config_file=/etc/postgresql/16/serviceflow/postgresql.conf -C listen_addresses
sudo install -o postgres -g postgres -m 0640 scripts/dev/postgres/pg_hba.conf \
  /etc/postgresql/16/serviceflow/pg_hba.conf
sudo pg_ctlcluster 16 serviceflow start
sudo systemctl enable postgresql@16-serviceflow.service
pg_lsclusters
pg_isready -h 127.0.0.1 -p 5433
```

Verify cluster identity and connect as the administrator with
`sudo -u postgres psql -X -p 5433 -d postgres`. For a **fresh, verified**
cluster create these login roles with independent passwords. Use `\password`
in psql so passwords stay out of scripts, command arguments, and terminal
output. Confirm `SHOW password_encryption;` returns `scram-sha-256` before
setting passwords.

```sql
CREATE ROLE armin LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test_security LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test_notifications LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\password armin
\password serviceflow_test
\password serviceflow_test_security
\password serviceflow_test_notifications
CREATE DATABASE serviceflow OWNER armin;
CREATE DATABASE serviceflow_test OWNER serviceflow_test;
CREATE DATABASE serviceflow_test_security OWNER serviceflow_test_security;
CREATE DATABASE serviceflow_test_notifications OWNER serviceflow_test_notifications;
REVOKE CONNECT, TEMPORARY ON DATABASE serviceflow, serviceflow_test,
  serviceflow_test_security, serviceflow_test_notifications FROM PUBLIC;
```

Create the three test targets when running the corresponding isolated suites.
Check each role owns only its own database and schema, can connect there, and
cannot connect to the other databases. Verify the role privilege flags and
the denial of `has_database_privilege` for test roles on `serviceflow`.
[Review and approve migrations separately for all four targets](development.md#postgresql-integration-and-schema-ownership).

## Provision or verify Redis

Reuse an authenticated loopback-only packaged Broker when configured. It uses
its packaged unit and state directory. Keep its existing persistence settings
and check its consumers before making configuration changes. To provision a
dedicated Broker on a fresh host, use the `broker` files below and enable
`serviceflow-redis@broker.service` after verifying port 6379 is free from
other listeners. The dedicated Broker template uses AOF. Run one Broker on
6379.

Use the checked-in `security` template for a fresh dedicated Security service.
Verify the unit name, service account, port and paths before installing.
Set `instances` below to the profiles you are provisioning, for example
`instances='broker security'` for a fresh host with port 6379 available.
Use independent passwords per instance. ACL templates require each password's
SHA-256 digest prefixed with `#`. Keep raw passwords in private local
configuration and protected scratch files during provisioning. Run these
commands without shell tracing.

```sh
umask 077
redis_material=$(mktemp -d)
instances=security
for instance in $instances; do
  openssl rand -hex 32 > "$redis_material/$instance.password"
  digest=$(tr -d '\n' < "$redis_material/$instance.password" | sha256sum | cut -d ' ' -f 1)
  sed "s/@PASSWORD_HASH@/#$digest/" "scripts/dev/redis/$instance.acl.in" > "$redis_material/$instance.acl"
done

sudo install -d -m 0755 /etc/sysusers.d
sudo install -m 0644 scripts/dev/redis/serviceflow-redis.sysusers.conf \
  /etc/sysusers.d/serviceflow-redis.conf
sudo systemd-sysusers /etc/sysusers.d/serviceflow-redis.conf
sudo install -m 0644 scripts/dev/redis/serviceflow-redis@.service /etc/systemd/system/
sudo install -d -m 0755 /etc/serviceflow/redis
for instance in $instances; do
  sudo install -o root -g "serviceflow-redis-$instance" -m 0640 \
    "scripts/dev/redis/$instance.conf" "/etc/serviceflow/redis/$instance.conf"
  sudo install -o root -g "serviceflow-redis-$instance" -m 0640 \
    "$redis_material/$instance.acl" "/etc/serviceflow/redis/$instance.acl"
done
sudo systemd-analyze verify /etc/systemd/system/serviceflow-redis@.service
sudo systemctl daemon-reload
sudo systemctl enable --now serviceflow-redis@security.service
```

Set the broker and Security URLs in private `.env` as
`redis://serviceflow:<instance-password>@127.0.0.1:6379/14` and
`redis://serviceflow:<instance-password>@127.0.0.1:6381/0` respectively.
Use the configured password for each instance. Remove the generated password
and ACL copies from private scratch storage after provisioning and updating
`.env`. Leave `REDIS_CACHE_URL` empty until needed. To provision Cache, use
the corresponding `cache` template on 6382. It uses eviction and keeps no
persistent data. Security uses `noeviction` with both snapshots and AOF
disabled. PostgreSQL journal recovery restores rate windows after a Security
restart.

```sh
redis-cli -h 127.0.0.1 -p 6379 --user serviceflow --askpass PING
redis-cli -h 127.0.0.1 -p 6381 --user serviceflow --askpass PING
systemctl show -p MainPID redis-server.service serviceflow-redis@security.service
```

Use `systemctl status` or `journalctl -u` with the corresponding unit to
diagnose failures. Use `sudo systemctl start`, `stop` or `restart` on that
unit during an approved maintenance window. Compare authenticated `INFO server`
run IDs and PIDs across the two endpoints. Unauthenticated commands should
receive `NOAUTH`. Application identities must be denied global flush and
server administration.

## Authentication readiness and troubleshooting

Generate independent development-only Django, OTP, authentication delivery
encryption, rate-limit, phone ownership, and notification dedupe keys.
Keyrings require JSON with 32-byte base64 values and an active ID present in
the ring. Keep standalone HMAC keys independently generated. Use fake SMS
and private file email in development and locmem or fake adapters in tests.
Enable `ACCOUNTS_REDIS_SECURITY_ENABLED` and
`NOTIFICATIONS_DISPATCH_ENABLED` after migrations, key validation, provider
configuration, and authenticated service checks.

Run the isolated Redis, Security, and Notifications lanes. Verify real OTP
issue, verify, expiry, replay, and recovery. Test Security restart and outage
with disposable processes and cloned ACL profiles. The Broker must retain
its independent run ID. Active and expired codes from the old Security
epoch must fail, a fresh code must work after journal recovery, and protected
operations must fail closed while Security is unavailable. Verify a real
worker can consume tasks with the Broker ACL.

For connection refusal on 5433, use `pg_lsclusters` and
`sudo pg_ctlcluster 16 serviceflow status` to identify the intended cluster.
Start only the verified dedicated cluster after approval, then use
`pg_isready -h 127.0.0.1 -p 5433` and `python backend/manage.py showmigrations`.
Use `pg_ctlcluster 16 serviceflow stop` or `restart` with administrator approval
for this cluster alone. A working 5432 endpoint does not verify 5433.

Start Django with `python backend/manage.py runserver 127.0.0.1:8001`. Check
the listener and `GET /api/v1/account/auth/csrf/`, then exercise synthetic email and
phone authentication and password recovery. Confirm a synthetic notification
passes through the outbox and worker to the local test provider. A responding
database and broker establish connectivity only.

For Booking maintenance templates, safe local runs, and the independent notification worker, see [Booking operations](booking-operations.md).

Use the [Notifications provider guide](notification-provider-adapters.md) to review default and retained route settings across the API, worker, dispatcher, and maintenance processes.

See [ticket conversations](../architecture/ticket-conversations.md) and [reporting and authorization](../architecture/reports.md) for the corresponding API, localization, and verification contracts.
