# Tenant Service Catalog operations

Apply the reviewed Tenant currency/key migration before the Catalog
service migration. The Catalog migration depends on the Tenant migration.
No service, offering, or currency is populated automatically. The normal
Global Catalog seed remains independent.

Verify the target database, role, host, port, owner, access grants and
existing migration history using the
[database runbook](tenant-operations.md#owner-controlled-native-isolated-databases).
Then review the generated SQL and targeted plan.

```sh
.venv/bin/python backend/manage.py sqlmigrate tenants 0002
.venv/bin/python backend/manage.py sqlmigrate catalog 0002
.venv/bin/python backend/manage.py migrate catalog 0002 --plan
.venv/bin/python backend/manage.py migrate catalog 0002 --noinput
.venv/bin/python backend/manage.py migrate --plan
.venv/bin/python backend/manage.py makemigrations --check --dry-run
```

Run the apply command only on an authorized and verified target when the
plan contains exactly the two approved migrations. The following query
must return both foreign keys as validated and non-deferrable. Django
migration drift checks do not inspect raw SQL constraints.

```sql
SELECT conname, convalidated, condeferrable, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE conrelid = 'catalog_staffservice'::regclass
  AND conname IN ('offering_member_tenant_fk', 'offering_service_tenant_kind_fk')
ORDER BY conname;
```

Use the existing PostgreSQL lane for direct-constraint and live concurrency
tests. Run regression tests in the matching security and Notifications
isolated lanes. New unit cases are collected by the default unit lane.
[Local test selection and safety](development.md#postgresql-integration-and-schema-ownership)

The schema is additive. If an application rollback is needed, retain the
schema and accounting metadata. Reversing the Catalog migration removes
commercial records and must be a separately reviewed destructive operation.
