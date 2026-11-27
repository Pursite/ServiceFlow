# ADR 0011 Provider-owned service terms

## Decision

Catalog owns tenant service definitions and individual StaffService offerings.
A definition is shared when it originates from a global template. A custom
definition belongs to the provider who creates its only offering. Template
provenance is protected, and the definition copies its display text on first
use. Each provider can override the copied display text for their own offering.

Each offering owns its price in integer minor units, actual service duration,
preparation and recovery buffers, activation state, and revision. An owner can
override the price and duration of another eligible active member's offering.
The member's overall provider eligibility can be disabled. Managers can inspect
employees' terms within their operational scope. Commercial overrides and
personal edits commit immediately and are audited.

The owner chooses the operating currency explicitly. The first offering freezes
the code and exponent, even when the offering is inactive. The API carries
Decimal strings, validates precision, and allows explicitly free services.

## Consequences

Stable service and offering IDs support historical references. Same-tenant
provider and service relationships are enforced by PostgreSQL composite foreign
keys, including the service definition kind. The existing tenant lock coordinates
mutations with publication, membership, provider eligibility, and currency.
Offering revisions detect stale term updates independently of the tenant revision.

Future bookings snapshot accepted terms and availability accounts for the
complete occupied interval. The Bookings release must integrate the provider
removal gate and lock ordering described in the
[Catalog architecture](../architecture/catalog.md#future-scheduling-and-bookings).
