# Iranian geographic catalog cutover

## Dataset and rights review

The selected upstream is [List of Cities in Iran v3.1.2](https://github.com/sajaddp/list-of-cities-in-Iran/releases/tag/v3.1.2), commit `a5e784cf9a815f8127fe18114add01d89dcdcd9c`. Its documented source year is 1404 SH. It distinguishes 1,481 real cities from 191 urban zones. The selected province and real-city files contain 31 and 1,481 records, respectively. English names are absent from the selected payloads.

Upstream declares GPL-3.0 for its repository. It draws from an official administrative workbook. Confirm the rights for the actual JSON, its source workbook, and the English supplement before enabling publication, exporting data to users, or distributing any copy. Record attribution and any license obligations in the deployment record. Keep the distribution package and repository free of the real payload pending clearance. The importer and CI tests use independently written code and synthetic fixtures.

| Asset | Path relative to the pinned raw repository | SHA-256 |
| --- | --- | --- |
| Provinces | `dist/json/provinces.json` | `01964b1c357eb21b0152382475357b40d3ca08057f08bba1a09b41161ac31a41` |
| Real cities | `dist/json/cities-filtered.json` | `75f4d297a03b8c6a76cdee7c51706bc585495035d5ef1e9d8a115205e5805457` |
| Manifest | `dist/manifest.json` | `0e74232858fcaa74f3a9ad5375519842061fb3b271d5b6845b51a7696ed11d03` |
| JSON schema | `dist/schema.json` | `6edc4fa314c462ccc0868db85b76026f141b4a1038cf2b94842b6f1c2521a140` |

Pinned raw repository prefix. [GitHub raw repository](https://raw.githubusercontent.com/sajaddp/list-of-cities-in-Iran/a5e784cf9a815f8127fe18114add01d89dcdcd9c/)

The four assets were read in memory on 2026-11-29 to verify the pinned
checksums, shape, and record counts. No copy was retained.

After rights clearance, acquire the four files in a restricted directory outside the source tree.

```bash
umask 077
install -d -m 700 /secure/iran-v3.1.2
cd /secure/iran-v3.1.2
iran_source=https://raw.githubusercontent.com/sajaddp/list-of-cities-in-Iran/a5e784cf9a815f8127fe18114add01d89dcdcd9c/dist
curl --fail --silent --show-error "$iran_source/json/provinces.json" -o provinces.json
curl --fail --silent --show-error "$iran_source/json/cities-filtered.json" -o cities-filtered.json
curl --fail --silent --show-error "$iran_source/manifest.json" -o manifest.json
curl --fail --silent --show-error "$iran_source/schema.json" -o schema.json
sha256sum provinces.json cities-filtered.json manifest.json schema.json
```

Compare the resulting hashes with the table before preparing the English names supplement. Record exact URLs, download date, release and verified hashes in the operator record. No upstream code is executed. Add an `english-names.json` object with `provenance`, `provinces`, and `cities`. The last two objects map decimal source ID strings to reviewed English display names. Record which names are verified English forms and which are transliterated in the provenance material. Where a province contains duplicate city names, check county/district against the reviewed source and provide distinguishing display names.

Optionally add `crosswalk.json`. Its `provinces` object maps source IDs to existing region PKs and its `cities` object maps source IDs to existing city UUIDs. An operator approves each match with province and additional geographic evidence. Never infer mappings from city name alone. The importer checks the selected name and parent and rejects competing source identities. New cities receive deterministic UUIDs. Subsequent publications reuse assigned IDs. A source release with renamed or reassigned IDs requires a separately reviewed crosswalk and code update.

## Review and publish

1. Review live identity and installed migrations with the owner. Confirm database, server address/port, session and effective roles, and current migration records. Keep scripts in the verified target environment. The development read-only baseline was `serviceflow`, role `armin`, host `127.0.0.1:5433`, with 249 countries, 3,858 regions, 4,998,779 cities, one import history row, zero saved preferences and zero business locations. Treat those counts as dated evidence.
2. Quiesce application writes for the cutover. Back up the verified target and review the archive with `pg_restore --list`. Test restoration through the approved backup/restore process on an authorized recovery target before proceeding. Keep the backup encrypted and access restricted because it includes unrelated application data. Use the owner's libpq credential configuration.

```bash
umask 077
pg_dump -h 127.0.0.1 -p 5433 -U armin -d serviceflow --format=custom --file=/secure/serviceflow-before-iran.dump
pg_restore --list /secure/serviceflow-before-iran.dump
```

3. Review migration SQL separately. The listing, plan, and SQL commands inspect schema. The Locations expansion builds an index and validates constraints on the existing city table. Allow a maintenance window for the table lock. Local execution of the subsequent migrations requires target-specific approval. Review and apply only the named targets and their verified dependencies. The coordinate removal is a distinct authorization because rollback recreates empty columns.

```bash
.venv/bin/python backend/manage.py showmigrations accounts locations tenants
.venv/bin/python backend/manage.py migrate --plan
.venv/bin/python backend/manage.py sqlmigrate accounts 0005
.venv/bin/python backend/manage.py sqlmigrate locations 0003
.venv/bin/python backend/manage.py sqlmigrate tenants 0003
.venv/bin/python backend/manage.py sqlmigrate tenants 0004
.venv/bin/python backend/manage.py migrate accounts 0005
.venv/bin/python backend/manage.py migrate locations 0003
.venv/bin/python backend/manage.py migrate tenants 0003
.venv/bin/python backend/manage.py migrate tenants 0004
```

4. Generate a read-only report after expanding the schema. Add `--crosswalk` only when a reviewed crosswalk exists. Review the inbound FK inventory, protected references, target identity, output counts, and reconfirmation totals. Resolve unexplained dependencies before authorizing the write. The command verifies the exact report fingerprint before any write.

```bash
.venv/bin/python backend/manage.py import_iran_locations --source-dir /secure/iran-v3.1.2
IRAN_CATALOG_PUBLICATION_ENABLED=true .venv/bin/python backend/manage.py import_iran_locations \
  --source-dir /secure/iran-v3.1.2 --apply --approve-fingerprint '<reviewed-fingerprint>' \
  --backup-reference '<reviewed-backup-reference>'
```

5. Confirm 1 selectable country, 31 provinces, 1,481 cities, stable mapped IDs, and unavailable retired references before deploying traffic. Expect existing businesses without current approved owner details or confirmed Iranian addresses to require remediation before going public. The publish transaction moves geographically affected approved and pending-review tenants to DRAFT, clears any invalid address confirmation, and audits the revision change. Accepted memberships and pending invitations persist. Publication and recipient invitations stay hidden until reconfirmation and explicit moderation.
6. Pruning requires one approval for a complete bounded plan. Review Locations
   migration `0004_iran_cleanup_checkpoint` before authorizing its application
   on the target. It adds checkpoint tables and lightweight statement triggers
   for geographic writes. It does not alter existing geographic rows.

```bash
SERVICEFLOW_ENV=development .venv/bin/python backend/manage.py cleanup_iran_locations --batch-size 10000
SERVICEFLOW_ENV=development IRAN_CATALOG_PUBLICATION_ENABLED=true .venv/bin/python backend/manage.py cleanup_iran_locations \
  --batch-size 10000 --apply --approve-fingerprint '<approved-cleanup-fingerprint>' \
  --backup-reference '<reviewed-backup-reference>'
```

The cleanup report binds the approved upper bounds per table, reviewed
references, target identity, active release, and geographic change counter.
Once started, re-run the same command to resume from its committed
checkpoint. Use `--max-batches` to pause after a chosen number of
transactions. The command scans primary-key ranges, deletes at most 10,000
rows per transaction, and rechecks foreign-key definitions, release,
target, geography revision, and live references. An unexpected geographic
change or database dependency invalidates the plan. Review a fresh plan
after resolving the cause. A reference that appears before a batch is
retained. A concurrent reference conflict rolls back that batch. On
completion, compare actual deletion counts and retained references with the
approved plan. Use ordinary ANALYZE or VACUUM only under the approved
maintenance policy. PostgreSQL may reuse freed space without shrinking files.

A failed publication rolls back atomically. An interrupted prune retains already committed batches. After an unexpected successful cutover, quiesce writes again, disable publication, and follow the approved restore procedure. Avoid a blanket restore over new business writes. Review point-in-time recovery or selective restoration on a separate authorized recovery target first. Keep schema and data rollback independent. Coordinate values dropped by migration 0004 require the backup for recovery.
