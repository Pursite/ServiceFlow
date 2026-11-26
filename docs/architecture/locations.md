# Locations foundation

The Locations app owns geographic reference data and the optional customer
preference. `Country → Region → City` is the catalog hierarchy. A city UUID is
the public selection identifier. Country is derived through the city’s region.
A nullable ISO subdivision suffix lets the catalog include regions without a
verified subdivision code. The schema and API are country-agnostic.

`UserLocationPreference` is keyed by its user and references a city. An
absent row means no preference. Geographic foreign keys protect referenced
rows. Admin supports activation and deactivation, and keeps existing catalog
identifiers and parents read-only. Deactivation leaves existing preferences
intact, with availability derived from the city and both ancestors.

Read selectors join the relevant catalog rows. Preference writes use short
PostgreSQL transactions. The Accounts actor lock revalidates the current user
snapshot and serializes writes even when there is no preference row yet. City
selection also locks the city and its active ancestors until commit. An
update that acquires these locks before deactivation can save the selection.
Once deactivated, that preference reports `is_available: false`. Requests
that select the city after deactivation are rejected.

Location is a product preference. It is separate from identity verification,
profile completion, and session assurance. The API saves only a selected city
and the update time. See the [Locations API and browser signup contract](../api/locations.md).

## Demonstration dataset

The bundled dataset contains Germany, three German regions, and Berlin,
Hamburg, and Munich. It is demonstration coverage and can be expanded by
reviewing additional records without changing the schema. The source file is
[demo_locations.json](../../backend/apps/locations/data/demo_locations.json).

- Country and region codes follow [ISO 3166](https://www.iso.org/iso-3166-country-codes.html).
- The three city records use [Berlin Q64](https://www.wikidata.org/wiki/Q64),
  [Hamburg Q1055](https://www.wikidata.org/wiki/Q1055), and
  [Munich Q1726](https://www.wikidata.org/wiki/Q1726). Only structured data under
  [Wikidata’s CC0 terms](https://www.wikidata.org/wiki/Wikidata:Licensing) is used.
  City UUIDs are UUIDv5 values derived from the canonical Wikidata entity URLs.
- The three cities use `Europe/Berlin` from the [IANA timezone database](https://github.com/eggert/tz/blob/main/zone1970.tab).

After the reviewed schema is applied and the database target is verified,
run `python backend/manage.py seed_locations` from the repository root in the
project virtual environment. The command validates the whole dataset before
inserting missing rows atomically. Identical records are skipped, conflicts
abort the operation, and the command leaves existing activation states and
customer preferences intact. Django startup does not run this command.

## Public landing and future frontend

Django renders a small public page at `/` without database or session access.
`/login`, `/signup`, and `/app` are future frontend routes. The landing page has
no navigation to them. A future deployment can delegate those paths and `/`
to React/Vite while Django continues to serve `/api/v1/` and `/admin/`.

## Future tenancy and discovery

A future Business or Tenant can reference one primary city. Detailed address
fields belong to the Business domain. An eventual branch model can introduce
additional city references. Geographic filtering is independent of tenant
authorization.

Business or service discovery can accept an explicit City UUID and return
paginated results ordered by a documented sort key with a stable ID
tiebreaker. The frontend can default to the customer’s available preference,
refetch after a change, and display an empty page when a city has no matches.
Without a usable preference, the frontend can offer a city prompt or general
discovery. Business and service discovery endpoints belong to the future catalog.

## Schema review and testing

Locations currently supplies model and test source. The repository owner will
review model fields and constraints before generating the initial Locations
migration. Applying it to development and any isolated test target requires
explicit authorization. The seed and database-dependent Locations tests
require the reviewed schema. A model-only branch is expected to trigger the
CI migration drift check until the approved migration is present.

Run `make check` and `make test-unit` during model review. After authorization,
use the [isolated PostgreSQL test workflow](../engineering/development.md)
for the Locations API and constraint tests and the Accounts workflow
regressions. The tests create their own catalog rows, so keep the isolated
targets unseeded.
