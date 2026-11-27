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

## Future Tenant integration

A tenant business can store a protected foreign key to its selected category.
Staff specialization rows can hold protected profession references. Future
onboarding and assignment services should check active status under a row
lock when creating or changing a selection. Existing references can still
resolve their catalog rows after deactivation.

Tenant-owned `Service`, `ServiceCategory`, and `StaffService` will extend this
Catalog app after Tenants exists. A tenant can create a custom service or
optionally copy values from a template and keep protected provenance. The
tenant service owns its actual price and duration, and `StaffService` owns
staff eligibility. Changes to the global template have no effect on tenant
service configuration. Booking and reporting can store the commercial facts
that applied when a booking was made. Global Catalog depends on no tenant or
booking models.

Tenants will own business identity, locations and profile, memberships, staff
profiles, and invitations. Tenant creation and public approval can proceed
while invitations are pending, declined, or expired. Membership takes effect
after explicit acceptance by a recipient who controls the matching verified
phone. Mandatory invitation SMS will use the durable Notifications outbox.
Existing account holders receive acceptance instructions. Recipients without
an account receive registration and acceptance instructions. Inviter-facing
responses protect account existence. Synchronous provider availability has
no bearing on tenant creation.
