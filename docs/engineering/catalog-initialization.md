# Catalog initialization and maintenance

Catalog schema and starter publication are separate operations. Keep
development, isolated test, and production credentials and targets separate.
From the repository root, validate the bundled UTF-8 dataset without
connecting to a database.

```sh
SERVICEFLOW_ENV=development .venv/bin/python backend/manage.py seed_catalog --validate-only
```

The starter file contains 8 categories, 12 professions, 94 distinct templates,
and 222 links. The links comprise 19 category–profession, 104 template–category,
and 99 template–profession links. Each starter entry has English and Persian
names. The command prints counts per entity and relationship and reports
invalid data before starting a transaction.

## Publish on an approved target

For native development, verify database `serviceflow`, owner and login role
`armin`, and PostgreSQL 16 at `127.0.0.1:5433`. Verify the actual connected
database, user, server endpoint, and migration history before applying the
reviewed migration. Credentials stay in the local environment. Keep
`PGHOSTADDR` and `PGSERVICE` unset. Review the SQL and migrate only when the
forward plan contains the intended Catalog migration. [Native service guide](native-services.md)

```sh
SERVICEFLOW_ENV=development .venv/bin/python backend/manage.py sqlmigrate catalog 0001
SERVICEFLOW_ENV=development .venv/bin/python backend/manage.py migrate catalog 0001 --plan
SERVICEFLOW_ENV=development .venv/bin/python backend/manage.py migrate catalog 0001 --noinput
SERVICEFLOW_ENV=development .venv/bin/python backend/manage.py seed_catalog
```

For a future deployment, the authorized operator uses the same commands with
`SERVICEFLOW_ENV=production` and the verified injected configuration. Apply
the reviewed schema before publishing the starter taxonomy. A second seed
run should report zero creates and no conflicts when the existing data agrees.
Check the [public endpoints](../api/catalog.md) with `lang=en` and `lang=fa`.

Use the existing [isolated PostgreSQL workflow](development.md#postgresql-integration-and-schema-ownership)
for integration tests. Once the migration is approved, the designated test
targets use their matching roles and `SERVICEFLOW_ENV=test`. Tests seed
within rollback fixtures or use uniquely named rows and targeted cleanup for
concurrency assertions. Development data is separate from all test lanes.

## Reconcile conflicts and curate entries

The seed command is atomic and insert-only. Existing matching slugs retain
their IDs, activation decisions, and extra associations. Conflicting copy,
sort order, suggested duration, missing expected links, or a duplicate
English template name assigned to a different slug cause rollback. The
command identifies the conflict by entity and slug. Review each reported
conflict before rerunning.

- For an intentional label, description, ordering, or duration change, keep
  the existing slug and align the bundled expectation with the approved copy.
- For a new association on an existing entry, create its target first and
  curate the link in Admin before making it a bundled expectation.
- Use Admin to add entries or deactivate retired choices. Deactivation keeps
  their IDs and links. Removing an entry from the starter file leaves the
  installed row in place. Slugs remain read-only after creation.
