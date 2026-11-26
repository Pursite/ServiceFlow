# GeoNames catalog import

GeoNames supplies populated places and administrative subdivisions worldwide
as UTF-8 tab-separated files. The catalog imports curated source snapshots
into PostgreSQL. Browsing uses the local catalog. Data quality, coverage, and
localized names vary by country and snapshot.

## Data attribution

Contains data from [GeoNames](https://www.geonames.org/), licensed under
[Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).
ServiceFlow filters feature codes, maps administrative identities, selects
display names, and generates local IDs. This data attribution applies to
imported GeoNames records and any GeoNames excerpts. The application code
retains its [MIT license](../../LICENSE). The demonstration seed retains its
[Wikidata and IANA provenance](../architecture/locations.md#demonstration-dataset).

## Prepare a snapshot

1. Download these files from the [official GeoNames dump directory](https://download.geonames.org/export/dump/)
   to a private directory outside the Git checkout. Use the same export day
   for the place, admin1, and alternate-name export. Keep the original files.
   - `countryInfo.txt`
   - `admin1CodesASCII.txt`
   - `allCountries.zip`
   - `alternateNamesV2.zip` for English and Persian names, when wanted
2. Create `manifest.json` with `snapshot_date` as the export date in
   `YYYY-MM-DD` form and a `files` object keyed by those exact filenames.
   For each file, set `url` to its official HTTPS URL in the dump directory,
   `bytes` to its file size, and `sha256` to the lowercase file digest. Use
   `sha256sum` and `stat -c %s` to check the values. The manifest pins the
   bytes you reviewed and records provenance. It is independent of source
   authentication during download. Verify HTTPS and the source export dates.
3. Review and apply the forward Locations migration on the approved target.
   The migration enables PostgreSQL's trusted `pg_trgm` extension. Where
   the migration role cannot install it, have an authorized database owner
   enable the extension first. Deploy the upgraded application before
   publishing cities without a verified region.

Keep the snapshot and manifest together for retries. Plan for several GiB
of free space for compressed sources, temporary tables, indexes, and WAL.
The disposable CI rehearsal checks at least 8 GiB of free disk and 4 GiB of
available memory, with a 55-minute job timeout and a 19-minute timeout per
complete import attempt. Measure the deployed environment separately.

## Validate and publish

Activate the project virtual environment and confirm the target Django
settings and database. Commands below use the development database name
as an example for an owner-approved import.

```bash
python backend/manage.py import_geonames \
  --source-dir /path/to/geonames --manifest /path/to/geonames/manifest.json --dry-run

python backend/manage.py import_geonames \
  --source-dir /path/to/geonames --manifest /path/to/geonames/manifest.json \
  --apply --expect-database serviceflow
```

A dry run uses session temporary tables and returns a JSON report without
changing catalog rows or creating a durable import record. Review country,
region and city counts, unresolved relationships, name coverage, excluded
records, and conflicts before applying. Application startup, API requests,
and migrations never trigger a download or import.

Publication commits one country and its coverage checkpoint at a time. If
interrupted, rerun with the same files and manifest. The importer restages
the snapshot and skips countries already published from it. A country with
an identity conflict retains its previous published state. Resolve it with
an explicit identity mapping before retrying. The importer preserves IDs,
preferences, manual activation states, and curated names. Source-managed
fields remain read-only in Admin until an operator opts the record out of
source-managed updates. Missing upstream records stay available or inactive
as previously configured and appear in the review counts. Review the prior
and current source IDs before deactivating them. If changing the optional
name archive after publication, prepare a subsequent dated snapshot.

## Coverage and CI

The importer accepts ISO-compatible countries and territories, and reports
nonstandard or retired source codes such as XK, AN, and CS. ADM1 regions
require matching country, admin1 token, and GeoNames ID in the place export.
GeoNames admin1 tokens are separate from ISO subdivision codes. Cities with
unresolved regions can remain selectable by country. A country marked
`limited` has an identified coverage gap, and `imported` describes successful
publication of the admitted source records.

The populated-place allowlist is `PPL`, `PPLA` through `PPLA5`, `PPLC`,
`PPLCD`, `PPLF`, `PPLG`, `PPLL`, `PPLR`, and `STLMT`. Population is
irrelevant to inclusion. Historical, abandoned, destroyed and neighborhood
records, among other excluded feature codes, appear in the source counts.
Names may be available only in the canonical form. [Feature definitions](https://www.geonames.org/export/codes.html)

Ordinary PR CI uses compact fixtures. For the same PR revision, dispatch the
existing CI workflow manually to rehearse the schema upgrade and import on
disposable PostgreSQL.

```bash
gh workflow run ci.yml --ref feat/locations-foundation -f geonames_rehearsal=true
```

The rehearsal logs worldwide row counts, actual stored English and Persian
coverage, priority-country cascade checks, resource use, and query plans.
Confirm those results for the final PR head before merging.
