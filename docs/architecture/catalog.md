# Global Catalog architecture

Catalog owns platform-wide reference data in PostgreSQL. Platform administrators
can add and maintain entries through Django Admin. Client applications select
active entries by their stable slugs through the [public API](../api/catalog.md).

| Entity | Responsibility |
| --- | --- |
| `BusinessCategory` | Flat classification of a business. |
| `Profession` | Occupation or specialization. |
| `ServiceTemplate` | Common personal-service offering with an optional suggested duration. |

Categories and professions have an optional many-to-many relationship.
Templates have optional many-to-many relationships to categories and to
professions. All three pairs use Django-managed join tables with indexed
foreign keys and unique pairs. The links support discovery, filters, and
onboarding suggestions. Membership roles govern commercial authorization, and
future staff-service assignments govern eligibility to perform a service.

Each model has a numeric primary key for foreign keys and a lowercase ASCII
slug for public identification. PostgreSQL enforces slug format and per-model
uniqueness, nonblank names, and nonnegative sort order. Template names are
also unique case-insensitively in English. Suggested duration is either
absent or positive. Admin and seeding set slugs on creation and preserve
them during edits. Direct ORM and SQL writes require the same discipline.

Deactivation preserves IDs and associations. Public lists expose only active
entries and apply active status to any category or profession used as a
filter. Admin keeps inactive entries and links visible for curation. Hard
deletes are disabled in Admin. Entries are ordered by configured sort order,
case-insensitive English name, and slug.

English is canonical and Persian is optional for manual entries. Admin and
initialization normalize text to NFC and preserve meaningful Persian
characters, including the zero-width non-joiner. The starter dataset provides
Persian names for all entries. See the [initialization runbook](../engineering/catalog-initialization.md).

## Tenant service catalog

Tenants owns membership, publication, and overall provider eligibility.
Catalog owns service identities and provider offerings. A tenant can have one
Service per active template selected for the first time. The Service keeps a
protected template reference and copies its English and Persian names and
descriptions. Providers can override this display text on their own
StaffService. Template deactivation blocks new selections and keeps existing
terms and references usable. Category and profession links rank suggestions.
All active templates remain selectable.

A custom Service is created together with its sole StaffService. Its provider
can edit the display text. Another provider can create a separate custom
identity with the same name. Service does not contain a price, duration, or
activation. Grouping is deferred. An offering links one tenant, provider
profile, and definition. Its UUID remains stable through edits and
deactivation. PostgreSQL rejects duplicate provider/service pairs, a second
offering of a custom definition, cross-tenant relationships, and values
outside the supported commercial bounds.

Amounts are stored as nonnegative integer minor units, with a maximum of
999999999999 minor units per offering. The owner explicitly configures one
operational currency. It locks once any offering exists, including inactive
rows. No currency or commercial terms are inferred for existing data.
Provider setup is optional and can proceed while provider eligibility is
disabled. See the [provider guide](../product/provider-services.md) and
[API contracts](../api/catalog.md#tenant-service-catalog).

### Currency registry

The bundled [currency registry](../../backend/apps/catalog/data/iso4217.json)
contains 155 supported codes with zero, two, or three decimal places. It is
derived from the SIX ISO 4217 Maintenance Agency List One XML published
2026-09-17. The source file SHA-256 is
`33139b438657d1cee116ba737807ea71d19d6de4b90f799a09c56f0cc6a1b0ff`.
The snapshot excludes historical codes, entries flagged as funds, and entries
without a supported numeric minor-unit exponent. This excludes test and
no-currency codes, metals, accounting units and the fund codes
`BOV CHE CHW CLF COU MXV USN UYI UYW XAD`. Ordinary shared currencies such
as XAF and XCG are included. Registry updates are reviewed with their impact
on existing tenants. The persisted code/exponent and amounts are never
silently converted or reinterpreted.
[SIX List One XML](https://www.six-group.com/dam/download/financial-information/data-center/iso-currrency/lists/list-one.xml)

### Writes and audit

Accounts user and session locks precede tenant, membership, profile, template
where relevant, service, and offering locks. The guard rechecks the active
member and any role before writing. A per-tenant lock also coordinates the
currency selection with offering creation. Offering-level revisions reject
stale terms changes independently of tenant profile revisions. Store one
durable creation key and normalized request fingerprint per offering. The
same authorized request returns current values even after edits or
template retirement. A different request under that key conflicts.

TenantAuditEvent records creation, activation, updated fields, currency, and
owner overrides in the same transaction. An override includes prior and new
price or duration values. Ordinary edits and owner overrides both reject stale
revisions. A no-op leaves revision, timestamps, and audit history unchanged.

## Future Scheduling and Bookings

Public visibility requires an approved business, an eligible account, active
membership, provider eligibility, valid currency, and an active offering.
Scheduling must also evaluate working intervals, business timezone, and
capacity. For a single service, occupied time starts at the appointment
start minus its preparation buffer and ends at the service end plus its
recovery buffer. The advertised duration excludes buffers. Buffer composition
for multiple services is a future Scheduling decision.

Booking and hold creation must coordinate with Catalog and Tenant writes by
locking account identities first, followed by tenant, relevant memberships,
provider profile, definitions as needed, and selected offerings in stable
order. The global provider identity coordinates future overlap checks when
one person works in several tenants. Recheck public and provider eligibility,
offering activation, and the offered revision under these locks before
establishing a new obligation. Require reconfirmation when commercial terms
have changed since selection. Deactivating an offering prevents new
reservations and leaves existing obligations intact.

Future BookingItem snapshots must include tenant, provider, service and
offering IDs, the accepted display name, unit price in minor units, currency
code and exponent, service duration, both buffers, and configuration revision.
Accepted holds and payment-pending commitments keep those terms until
authoritative resolution or expiration. Payments and reporting use the
accepted snapshots. A zero-priced booking must never submit a zero-amount
payment transaction. Booking-dependent deposit and cancellation policies
belong to later work.

The Tenant provider removal gate remains fail-closed when Bookings is
installed without the required integration. The release must implement the
locked unresolved-obligation check, including obligations for inactive
offerings. Test deactivation against accepted reservations, holds, concurrent
booking creation, stale terms, and independent same-user memberships across
tenants before release.
