#!/usr/bin/env bash
set -euo pipefail

if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_KIND:-}" != github-hosted ||
      "${SERVICEFLOW_ENV:-}" != test || -e .env || -L .env ]]; then
  echo "PostgreSQL provisioning requires an isolated GitHub-hosted test job." >&2
  exit 1
fi
case "${1:-}" in
  postgresql) database=serviceflow_test ;;
  bookings) database=serviceflow_test_bookings ;;
  payments) database=serviceflow_test_payments ;;
  tickets) database=serviceflow_test_tickets ;;
  wallets) database=serviceflow_test_wallets ;;
  security) database=serviceflow_test_security ;;
  notifications) database=serviceflow_test_notifications ;;
  *) echo "Expected a PostgreSQL test lane." >&2; exit 2 ;;
esac

: "${RUNNER_TEMP:?}" "${GITHUB_ENV:?}" "${GITHUB_RUN_ID:?}"
container="serviceflow-ci-${GITHUB_RUN_ID}-$(openssl rand -hex 6)"
admin_password=$(openssl rand -hex 32)
test_password=$(openssl rand -hex 32)
printf '::add-mask::%s\n' "$admin_password" "$test_password"

POSTGRES_PASSWORD="$admin_password" docker run --detach --rm --name "$container" \
  --label "org.serviceflow.ci-run=$GITHUB_RUN_ID" --publish 127.0.0.1::5432 \
  --env POSTGRES_USER=ci_admin --env POSTGRES_PASSWORD --env POSTGRES_DB=postgres \
  postgres:16@sha256:3950ad7c3148ca2175ef1b6c36c9efbf78957ae8fbe8b3a5d7c35af50500382f >/dev/null
trap 'docker rm -f "$container" >/dev/null || true' EXIT
test "$(docker inspect -f '{{index .Config.Labels "org.serviceflow.ci-run"}}' "$container")" = "$GITHUB_RUN_ID"
binding=$(docker port "$container" 5432/tcp)
[[ "$binding" =~ ^127\.0\.0\.1:([0-9]+)$ ]]
port="${BASH_REMATCH[1]}"

for attempt in {1..30}; do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U ci_admin -d postgres >/dev/null; then
    break
  fi
  sleep 1
done
docker exec "$container" pg_isready -h 127.0.0.1 -U ci_admin -d postgres >/dev/null

PGPASSWORD="$admin_password" docker exec -i --env PGPASSWORD "$container" \
  psql -X -q -h 127.0.0.1 -U ci_admin -d postgres -v ON_ERROR_STOP=1 \
  -v database="$database" -v role_password="$test_password" <<'SQL'
CREATE ROLE :"database" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  PASSWORD :'role_password';
CREATE DATABASE serviceflow;
REVOKE ALL ON DATABASE serviceflow FROM PUBLIC;
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
REVOKE ALL ON DATABASE template1 FROM PUBLIC;
CREATE DATABASE :"database" OWNER :"database";
REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO :"database";
SQL

export TEST_DB_NAME="$database" TEST_DB_USER="$database" TEST_DB_HOST=127.0.0.1
export TEST_DB_PORT="$port" TEST_DB_PASSWORD="$test_password" DB_SSLMODE=disable
PYTHONPATH=backend DJANGO_SETTINGS_MODULE=config.settings python - <<'PY'
import django

django.setup()
from django.db import connection

expected = connection.settings_dict["NAME"]
with connection.cursor() as cursor:
    cursor.execute(
        """
        SELECT current_database(), current_user,
               current_setting('server_version_num')::integer / 10000,
               d.datdba = r.oid,
               NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls),
               has_database_privilege(current_user, 'serviceflow', 'CONNECT'),
               to_regclass('django_migrations') IS NULL
        FROM pg_roles r JOIN pg_database d ON d.datname = current_database()
        WHERE r.rolname = current_user
        """
    )
    if cursor.fetchone() != (expected, expected, 16, True, True, False, True):
        raise SystemExit("Refusing to migrate: CI database ownership, identity or freshness check failed.")
PY
python backend/manage.py migrate --noinput
PYTHONPATH=backend DJANGO_SETTINGS_MODULE=config.settings python - <<'PY'
import django

django.setup()
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

executor = MigrationExecutor(connection)
executor.loader.check_consistent_history(connection)
if executor.migration_plan(executor.loader.graph.leaf_nodes()):
    raise SystemExit("CI test schema did not reach all migration leaves.")
PY

if [[ "$database" == serviceflow_test_tickets ]]; then
  PGPASSWORD="$admin_password" docker exec -i --env PGPASSWORD "$container" \
    psql -X -q -h 127.0.0.1 -U ci_admin -d "$database" -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE serviceflow_ticket_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT serviceflow_ticket_runtime TO serviceflow_test_tickets;
SQL
  PGPASSWORD="$test_password" docker exec -i --env PGPASSWORD "$container" \
    psql -X -q -h 127.0.0.1 -U "$database" -d "$database" -v ON_ERROR_STOP=1 \
    < scripts/ci/ticket-runtime-grants.sql
fi

if [[ "$database" == serviceflow_test_wallets ]]; then
  PGPASSWORD="$admin_password" docker exec -i --env PGPASSWORD "$container" \
    psql -X -q -h 127.0.0.1 -U ci_admin -d "$database" -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE serviceflow_wallet_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT serviceflow_wallet_runtime TO serviceflow_test_wallets;
SQL
  PGPASSWORD="$test_password" docker exec -i --env PGPASSWORD "$container" \
    psql -X -q -h 127.0.0.1 -U "$database" -d "$database" -v ON_ERROR_STOP=1 \
    < scripts/ci/wallet-runtime-grants.sql
fi

if [[ "$database" == serviceflow_test_payments ]]; then
  PGPASSWORD="$admin_password" docker exec -i --env PGPASSWORD "$container" \
    psql -X -q -h 127.0.0.1 -U ci_admin -d "$database" -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE serviceflow_payment_web NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_payment_callback NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_payment_verifier NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE serviceflow_payment_application NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT serviceflow_payment_web, serviceflow_payment_callback, serviceflow_payment_verifier,
      serviceflow_payment_application TO serviceflow_test_payments;
SQL
  PGPASSWORD="$test_password" docker exec -i --env PGPASSWORD "$container" \
    psql -X -q -h 127.0.0.1 -U "$database" -d "$database" -v ON_ERROR_STOP=1 \
    < scripts/ci/payment-runtime-grants.sql
fi

{
  printf '%s\n' "CI_POSTGRES_CONTAINER=$container" "TEST_DB_NAME=$database" "TEST_DB_USER=$database"
  printf '%s\n' "CI_POSTGRES_CONTAINERS=${CI_POSTGRES_CONTAINERS:-} $container"
  printf '%s\n' "TEST_DB_HOST=127.0.0.1" "TEST_DB_PORT=$port" "TEST_DB_PASSWORD=$test_password"
  printf '%s\n' "DB_SSLMODE=disable"
} >> "$GITHUB_ENV"
trap - EXIT
