# Dedicated native Ubuntu services

ServiceFlow's development topology is PostgreSQL `16/serviceflow` on
`127.0.0.1:5433`, Redis Broker on 6379, Redis Security on 6381, and an optional
Cache on 6382. Docker is used by hosted CI only. Fresh machines need Python
3.14, the PostgreSQL 16 and `postgresql-common` packages, and Ubuntu's
`redis-server` and `redis-tools` packages.

## Host retirement review

Retirement is an administrator-approved change. Review the exact identities
again immediately before any removal. Stop the affected operation if the
inventory has changed or a resource serves an unapproved consumer.

- Ubuntu PostgreSQL `16/main` was found on 5432 with data in
  `/var/lib/postgresql/16/main`, configuration in `/etc/postgresql/16/main`,
  and unit `postgresql@16-main.service`. With
  `sudo -u postgres psql -X -p 5432 -d postgres` in a read-only transaction,
  inspect `pg_database`, login roles and ownership, `pg_stat_activity`,
  external tablespaces, WAL and configuration paths. Record the findings in
  a redacted retirement manifest. Review the cluster log path as well.
- The old repo-owned cluster was last configured on 5433 at
  `.local/postgres/data`. Verify its resolved path, owner, running processes,
  mounts, links and associated files before quarantining only `.local/postgres`.
  Keep any former recovery path confined to its approved quarantine.
- Verify the old `redis-server.service` on 6379 and its consumers. Inspect
  `/var/lib/redis` and confirm the specific persistence files with their
  ownership. Keep the packaged unit, config and state directory.
- Verify the full IDs and Compose labels for `luxury-perfume-web-1`,
  `luxury-perfume-celery-1`, `luxury-perfume-db-1`, `luxury-perfume-redis-1`,
  `luxury-perfume-integration-integration-db-1` and
  `luxury-perfume-integration-integration-redis-1`. Recheck consumers of the
  `luxury-perfume_postgres_data` and `luxury-perfume_redis_data` volumes and
  members of both Luxury Perfume networks. The separate `codex` Docker
  resources and application source repositories are outside retirement.

After explicit manifest approval, gracefully stop the verified app processes.
For the named Docker stack, stop web and worker before database and Redis.
Use `docker rm`, `docker volume rm`, and `docker network rm` only for the
approved named entries after verifying stopped state, zero volume consumers,
and empty networks. Use `sudo pg_ctlcluster 16 main stop` and verify it is down
before the scoped `sudo pg_dropcluster 16 main`. The latter can remove
external WAL, tablespace and log paths as well as data and config. Use
`sudo systemctl disable --now redis-server.service` after checking dependents.
Quarantine only the approved Redis artifacts. Reinspect exact private
quarantine paths before final deletion after successful cutover. Avoid global
prune, global flush, package purges, or deleting project repositories.

## Provision PostgreSQL 16

Verify 5433 and both dedicated paths are free. As an authorized administrator,
create the cluster and install the scoped HBA before starting it.

```sh
sudo pg_createcluster --port=5433 --datadir=/var/lib/postgresql/16/serviceflow \
  --start-conf=auto 16 serviceflow -- --auth-local=peer --auth-host=scram-sha-256
sudo pg_conftool 16 serviceflow set listen_addresses 127.0.0.1
sudo install -o postgres -g postgres -m 0640 scripts/dev/postgres/pg_hba.conf \
  /etc/postgresql/16/serviceflow/pg_hba.conf
sudo pg_ctlcluster 16 serviceflow start
pg_lsclusters
pg_isready -h 127.0.0.1 -p 5433
```

Verify cluster identity and connect as the administrator with
`sudo -u postgres psql -X -p 5433 -d postgres`. For a **fresh, verified**
cluster create these login roles with independent passwords. Use `\password`
in psql so passwords stay out of scripts, command arguments, and terminal
output. Verify the server uses SCRAM password encryption before setting them.

```sql
CREATE ROLE serviceflow LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test_security LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_test_notifications LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\password serviceflow
\password serviceflow_test
\password serviceflow_test_security
\password serviceflow_test_notifications
CREATE DATABASE serviceflow OWNER serviceflow;
CREATE DATABASE serviceflow_test OWNER serviceflow_test;
CREATE DATABASE serviceflow_test_security OWNER serviceflow_test_security;
CREATE DATABASE serviceflow_test_notifications OWNER serviceflow_test_notifications;
REVOKE CONNECT, TEMPORARY ON DATABASE serviceflow, serviceflow_test,
  serviceflow_test_security, serviceflow_test_notifications FROM PUBLIC;
```

Check each role owns only its own database and schema, can connect there, and
cannot connect to the other databases. Verify the role privilege flags and
the denial of `has_database_privilege` for test roles on `serviceflow`.
[Review and approve migrations separately for all four targets](development.md#postgresql-integration-and-schema-ownership).

## Provision Redis

The checked-in templates under `scripts/dev/redis/` are for these local
instances. Verify all unit names, service accounts, ports, and paths are free.
Use independent passwords per instance. The ACL templates require each
password's SHA-256 digest prefixed with `#`. Keep raw passwords only in the
private environment and short-lived protected files while provisioning. Never
paste passwords into command arguments or trace logs.

```sh
umask 077
redis_material=$(mktemp -d)
for instance in broker security cache; do
  openssl rand -hex 32 > "$redis_material/$instance.password"
  digest=$(tr -d '\n' < "$redis_material/$instance.password" | sha256sum | cut -d ' ' -f 1)
  sed "s/@PASSWORD_HASH@/#$digest/" "scripts/dev/redis/$instance.acl.in" > "$redis_material/$instance.acl"
done

sudo install -m 0644 scripts/dev/redis/serviceflow-redis.sysusers.conf \
  /etc/sysusers.d/serviceflow-redis.conf
sudo systemd-sysusers /etc/sysusers.d/serviceflow-redis.conf
sudo install -m 0644 scripts/dev/redis/serviceflow-redis@.service /etc/systemd/system/
sudo install -d -m 0755 /etc/serviceflow/redis
for instance in broker security cache; do
  sudo install -o root -g "serviceflow-redis-$instance" -m 0640 \
    "scripts/dev/redis/$instance.conf" "/etc/serviceflow/redis/$instance.conf"
  sudo install -o root -g "serviceflow-redis-$instance" -m 0640 \
    "$redis_material/$instance.acl" "/etc/serviceflow/redis/$instance.acl"
done
sudo systemd-analyze verify /etc/systemd/system/serviceflow-redis@.service
sudo systemctl daemon-reload
sudo systemctl enable --now serviceflow-redis@broker.service serviceflow-redis@security.service
```

Set the broker and Security URLs in private `.env` as
`redis://serviceflow:<instance-password>@127.0.0.1:6379/14` and
`redis://serviceflow:<instance-password>@127.0.0.1:6381/0` respectively.
Use only the password generated for that instance. Leave `REDIS_CACHE_URL`
empty until Cache is needed. Remove the generated password and ACL copies
from the private scratch directory after provisioning and updating `.env`.
Start and stop Cache with `sudo systemctl start serviceflow-redis@cache.service`
and `sudo systemctl stop serviceflow-redis@cache.service` for its smoke test.

Use `systemctl status serviceflow-redis@broker.service` and the analogous
Security and Cache units. Use `sudo systemctl restart serviceflow-redis@security.service`
only during an authorized test or maintenance window. Authenticate interactively
with `redis-cli -h 127.0.0.1 -p 6379 --user serviceflow --askpass PING`.
Check each host port independently. Compare `INFO server` run IDs and PIDs
with unit status, and verify each state directory and persistence policy.
Unauthenticated commands should receive `NOAUTH`. Application identities
must be denied global flush and server administration.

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
the listener and `GET /api/v1/auth/csrf/`, then exercise synthetic email and
phone authentication and password recovery. Confirm a synthetic notification
passes through the outbox and worker to the local test provider. A responding
database and broker establish connectivity only.
