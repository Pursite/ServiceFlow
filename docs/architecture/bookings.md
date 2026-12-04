# Bookings

Bookings owns temporary holds, confirmed occupancy, accepted terms, bilateral appointment changes, and history. It uses the same service and calendar rules for all categories. Accounts owns the global user, Tenants owns membership and provider eligibility, Catalog owns offers, and Scheduling owns the calendar and advisory start calculation.

## Admission and placement

A customer needs a full public session and a completed profile with first and last names and a verified phone. The hold command accepts a published tenant, an eligible provider, an ordered selection of one to five distinct offerings and their revisions, and a minute-precision start. Work fits through the end of provider recovery and the configured gap. The provider and customer must be distinct global users. One live hold per customer and four per provider apply across workspaces. A preview hold lasts twelve minutes at most and ends at the earlier of that deadline or the start of preparation.

Enable `BOOKINGS_PREVIEW_HOLDS` explicitly in development or isolated tests. Production settings and the command independently keep preview admission disabled. The hold screen shows the deadline and release action. A preview hold has no payment success control.

A booking has ordered, immutable Catalog snapshots and two UTC occupancy rows. The provider's physical interval includes preparation, internal service transitions, and the trailing minimum. The customer's physical interval is the visible appointment. A global-user GiST exclusion protects physical occupancy across tenants and roles. A second exclusion compares customer rows padded by 30 minutes at the end. This leaves an exact 30-minute separation in either insertion order. Cross-role comparisons use physical ranges. All intervals are half-open.

`HELD` and `CONFIRMED` use explicit blocking flags. Reads immediately disregard holds at their deadline. Admission and appointment commands expire due competing holds under Booking row locks before writing. Run `maintain_bookings --limit 100` periodically to expire abandoned holds and requests and relay notices. This command is recoverable and bounded. See the [Booking operations guide](../engineering/booking-operations.md) for the timer and dispatcher. Time-sensitive decisions use `clock_timestamp()` after acquiring locks.

## Lifecycle and history

A live hold can be released by its customer or confirmed exactly once by the protected verified-receipt boundary. A late or otherwise unsafe verified receipt has one persisted reconciliation disposition. Catalog deactivation leaves accepted terms intact. Loss of publication or provider safety eligibility prevents confirmation, with reconciliation handled by Payments. Missing authoritative proof fails closed.

A confirmed appointment remains confirmed through its upcoming, ongoing, and past views. Visible start and end determine the view. Elapsed time provides no evidence about attendance or fulfillment. No automatic financial settlement occurs. Users can submit informational complaints through [Tickets](tickets.md). Financial dispute resolution remains outside Tickets and Booking lifecycle decisions.

A participant may propose cancellation or rescheduling before provider preparation begins. Only the other participant decides, with a single pending request per booking and up to three new requests per participant per 24 hours. The earliest of 24 hours, original preparation, and proposed preparation bounds the response deadline. Withdrawal, expiry, and rejection preserve the original interval. A successful move rechecks current eligibility, market and medical compatibility, calendar, window, notice, grid, and all other occupancy. It retains accepted terms, excludes only its own original reservation in the conflict check, and replaces both occupancy rows and the booking placement atomically.

Accepted bilateral cancellation records return of the original deposit with no compensation. Unilateral customer cancellation preserves the tenant's deposit entitlement. Unilateral provider-side cancellation records the deposit refund and applicable additional compensation. A narrow recovery command lets an independent tenant owner act when the assigned provider account is ineligible, with permissioned platform fallback when an independent eligible owner is unavailable. Neither recovery route acts as a bilateral counterparty. Booking records typed obligations. [Wallets](wallets.md) defines internal accounting, rounded compensation, and reserved deposits. Payments funds eligible bookings through the protected atomic receipt handoff. Live processing requires separate deployment approval.

Wallets' overdue-compensation predicate applies to new availability, holds, and confirmation. A verified receipt that can no longer confirm follows the existing reconciliation path. Existing confirmed appointments, occupancy, cancellations, rescheduling, and participant access keep their existing rules.

## Integrity and locks

Scope FKs tie the booking profile, global provider, and tenant to one Membership. Item scope FKs tie each booked offering and service to the same tenant and profile. SQL checks and deferred triggers enforce valid shape, two matching occupancy rows, item cardinality and total, and consistency of frozen buffer math with placement. Snapshot guards reject accepted terms changes. Aggregate checks run on relevant inserts, updates, and deletes. Every Booking lifecycle revision is bound to an append-only event. Change requests have immutable proposals and protected terminal decisions. Receipt reconciliation has its own idempotent event semantics without advancing the lifecycle.

Acquire the shared medical policy lock, sorted global account locks, session, Tenant, memberships, StaffProfile, policy, Catalog definitions/offerings, sorted Booking rows and then scoped children. Owner identity and membership used for admission are revalidated. An expiry worker takes only Booking and child locks. A bounded retry occurs after rollback for transient lock failure. Request keys bind both the actor and original command, and replay leaves the state and audit untouched. Notifications use a separate delivery lock acquired after the relevant domain locks.

Scheduling checks occupancy by global user. A schedule reduction compares lost working coverage to all affected still-required provider ranges. Disablement, departure, membership deactivation, and archive consult current obligations. The Tenant lock serializes archive with new admissions. Suspension, offering deactivation, and publication withdrawal preserve existing commitments and allow scoped participant resolution.

## Privacy and notifications

Participants can read their own accepted services and private request reasons. Only the assigned provider can read the current customer name for a previously confirmed appointment. Business summaries carry a booking reference, provider, time, and state. Managers are limited to themselves and scoped active employees. Customer identifiers, reasons, prices, and medical service details stay out of these summaries and out of transport messages.

Commit one notice intent per event and recipient. Relay to the existing encrypted outbox with stable dedupe and final recipient and relevance checks under the worker's submission-start transaction. Prefer a supported verified Iranian mobile route, then a verified email route. The current production Twilio adapter has no Iranian route. Production external delivery therefore needs verified email or a separately approved Iranian SMS integration. In-app history remains available to eligible participants. External messages use neutral English or Persian copy and the authenticated appointments page. The delivery log keeps safe status and correlation data.

See the [Payments architecture](../architecture/payments.md) for the current checkout, funding, and production activation boundary.

See [ticket conversations](../architecture/ticket-conversations.md) and [reporting and authorization](../architecture/reports.md) for the corresponding API, localization, and verification contracts.
