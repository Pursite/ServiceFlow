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

Amounts are exact whole Iranian toman in `StaffService.price_tomans`, from
zero through 999,999,999. API price fields use integer strings and the fixed
`TOMAN` unit. The workspace and public menus display the localized amount and
unit. Provider setup is optional and can proceed while provider eligibility
is disabled. [Provider guide](../product/provider-services.md) ·
[API contracts](../api/catalog.md#tenant-service-catalog)

### Medical appointments

The `medical-dental` category links to regulated specialty classifications in
Profession. TenantMedicalSpecialty describes the scope of the business.
StaffProfession assigns a specialty to a particular member. A medical
ServiceTemplate is marked explicitly so removing a category link cannot make
it usable as a nonmedical template. Medical offers use the same Service and
StaffService models. An active medical offering needs a matching provider
specialty, and a medical template must be linked to that specialty. See
[ADR 0015](../adr/0015-iran-market-and-medical-appointments.md).

### Writes and audit

Accounts user and session locks precede tenant, membership, profile, template
where relevant, service, and offering locks. The guard rechecks the active
member and any role before writing. A shared Catalog policy lock serializes
workspace writes with Catalog classification edits. Offering-level revisions reject
stale terms changes independently of tenant profile revisions. Store one
durable creation key and normalized request fingerprint per offering. The
same authorized request returns current values even after edits or
template retirement. A different request under that key conflicts.

TenantAuditEvent records creation, activation, updated fields, the TOMAN price unit, and
owner overrides in the same transaction. An override includes prior and new
price or duration values. Ordinary edits and owner overrides both reject stale
revisions. A no-op leaves revision, timestamps, and audit history unchanged.

## Future Scheduling and Bookings

Public visibility requires an approved business, an eligible account, active
membership, provider eligibility, and an active compatible offering.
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
offering IDs, the accepted display name, whole-toman unit price and TOMAN denomination, service duration, both buffers, and configuration revision.
Accepted holds and payment-pending commitments keep those terms until
authoritative resolution or expiration. Payments and reporting use the
accepted snapshots. A zero-priced booking must never submit a zero-amount
payment transaction. Booking-dependent deposit and cancellation policies
belong to later work.

The Tenant provider removal gate reads active Booking obligations under
shared locks, including bookings for inactive offerings. Test deactivation against accepted reservations, holds, concurrent
booking creation, stale terms, and independent same-user memberships across
tenants before release.

See the [Bookings architecture](bookings.md) for accepted-term snapshots and
transactional occupancy rules.
