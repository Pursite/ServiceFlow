# Scheduling and availability

Scheduling stores a calendar and booking policy for a tenant membership's `StaffProfile`. The global Accounts identity coordinates Booking overlap protection when the same person provides services in several businesses. Each calendar is private to its active member, and provider enablement is an independent Tenant decision. An active member can prepare a calendar in an editable workspace while disabled. There are no separate business-opening or medical calendars.

## Calendar

Weekly working and break rows use ISO weekday numbers starting with Monday at zero and half-open local-minute ranges. A positive date override replaces that date's weekly coverage, including recurring breaks. Clearing the override restores the weekly rules. Absolute time blocks subtract time from either source and cover daily breaks, closures, and vacations. Working segments that cross midnight are entered as separate rows and can join across a local date boundary. A break must fit the weekly work union. Adjacent intervals are valid.

The local zone is `Asia/Tehran`. Convert local working and blocking boundaries through IANA rules and perform durations and comparisons in UTC. Ambiguous work bounds resolve inward and blocks resolve outward. Local date and rolling cutoff boundaries use the earlier ambiguous occurrence. Nonexistent boundaries snap to the first valid wall minute and nonexistent grid starts are omitted. Distinct UTC instants in a repeated wall period may both be offered. Intervals, occupancy, and booking windows use half-open bounds. Durations use elapsed time.

Capture authoritative time once. Minimum notice is elapsed time, applies to the customer-visible start, and advances in both modes. Rolling horizons advance by local calendar days. Fixed start and last dates are local Gregorian dates. The last date ends at the next local midnight, and a fixed window never renews automatically. The customer's start may precede the window cutoff while the appointment finishes later. Preparation cannot begin in the past, and the complete occupied interval must fit the effective calendar. The provider chooses a 5-, 10-, 15-, or 30-minute start grid. The start grid has no effect on interval or duration precision.

For an ordered set of offerings, reserve the first preparation, each service, the maximum of adjacent recovery and preparation between services, then the greater of the last recovery and the configured appointment gap. The next appointment reserves its own entry preparation. The customer-visible duration includes internal transitions. For example, 30 and 20 minute services with adjacent buffers of 10 and 15 minutes yield a 65-minute advertised bundle. If the first preparation is five minutes and the trailing maximum is ten minutes, a 10:00 start occupies `[09:55, 11:15)`.

## Storage and request bounds

The one-to-one policy holds aggregate revision and UTC timestamps. A provider with no stored policy receives virtual defaults at revision zero and has no capacity. Rows reference the policy with protected foreign keys. Membership is the single tenant ownership path. PostgreSQL range checks reject empty or unbounded values, out-of-day minute ranges and explicit timestamp infinities. GiST exclusion constraints prevent same-scope overlap. Local-minute bounds allow an exclusive upper value of 1,440. The date index supports bounded override selection. The initial migration creates `btree_gist` if needed. Reversing Scheduling drops its tables and retains the shared extension. On an existing environment, verify the migration role's permission to create the trusted extension or arrange a reviewed owner-managed installation. Review the foreign-key lock on the StaffProfile table before rollout.

Scope a request through current publication and Catalog eligibility, bulk-fetch the selected offerings, and require matching offering revisions. Fence calendar queries with the aggregate revision and retry once on a concurrent change. Expand at most seven requested local dates plus padding for the bundle, with up to 2,016 wall grid points before timezone conversion. Use sorted interval unions and subtraction with a linear fit sweep. Response cost is bounded independently of a provider's total block history. Every result is advisory. The API emits a projection of available starts without any private schedule or occupancy information.

Authenticated availability and mutation attempts use separate atomic budgets in Redis Security under the existing restricted ACL. Budgets are charged after full-session permission and before request parsing or occupancy work. The minute limits for actor, immediate address, and global operation are 30/240/1,200 for availability and 30/180/600 for mutations. Replies include `Retry-After` on exhaustion. An unavailable limiter fails closed. These short-lived counters are independent of Accounts' durable authentication journal and reset on a Redis restart. Keep production ingress rate limits in place to cover traffic rejected before session assurance and to account for reverse-proxy address aggregation. Request IDs and safe outcome codes support operational diagnosis. Appointment selections and medical offering details belong outside general logs.

## Transaction and Booking contracts

Advisory reads use PostgreSQL time when evaluating Booking occupancy.
The [global occupancy decision](../adr/0017-global-booking-occupancy.md)
records how Bookings implements the cross-workspace contract from ADR 0016.

A mutation takes the existing shared medical Catalog policy lock and reuses Tenant authorization. Obtain relevant global Accounts rows in PK order, the authenticated session, Tenant, Membership, StaffProfile, policy, and scoped child rows as needed. Relevant phone-ownership operations keep their established advisory lock ordering. Geography retains its separate established protocol. The shared medical policy lock must also precede account and tenant locks for Booking commands that coordinate publication, provider eligibility, and offerings. Booking commands take sorted Catalog definition and offering locks after the provider and policy, then Booking rows. Cross-tenant occupancy is keyed by global provider after the Accounts lock. Tenant archive shares the Tenant lock; a future archive needing Accounts locks must take them first. Account, Tenant, Catalog, and Scheduling operations must keep this order when authorizing holds or confirmation.

Each effective Scheduling write increments the revision and creates a sanitized audit record in the same transaction. The tenant-wide owner audit projection excludes these private events. State replacements and scoped time block keys support explicit retries without a Scheduling receipt table. Compare `If-Match` while holding the provider lock even when the policy row has yet to be created.

Bookings supplies authoritative global-user occupancy and checks a proposed
calendar change against active obligations under the shared locks. Existing
appointments keep their accepted preparation, service, recovery, and gap
requirements. Capacity reductions wait for authorized cancellation or
successful rescheduling. Pending change requests preserve the original
interval. Booking-window, grid, and gap edits govern new admissions. See the
[Bookings architecture](bookings.md).

### Appointment changes

Bookings owns live occupancy and its protection during cancellation and
rescheduling. It records deposit-related obligations for Payments and Wallets.
Elapsed appointments provide no attendance or fulfillment outcome. See the
[Bookings architecture](bookings.md) and [Booking operations guide](../engineering/booking-operations.md).
