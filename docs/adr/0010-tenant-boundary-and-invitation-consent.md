# ADR 0010 Tenant boundary and invitation consent

Platform approval gates invitation discovery, consent, and SMS. Invitations
and durable delivery intents may be prepared before approval. Their seven-day
lifetime starts at creation. See the Tenant architecture for withdrawal,
reapproval, and the worker submission boundary.

Tenant is the commercial aggregate. Account identity stays global, while
each tenant's active Membership determines its supported private operations.
The tenant row serializes commercial mutations, and explicit services
enforce ownership, transitions, and nested-resource scope. The public UUID
is a stable reference and does not convey authority. Active owner
cardinality is enforced in PostgreSQL and preserved by creation and
removal services.

Verified-phone ownership and recipient consent are necessary for membership
created by an invitation. A durable intent commits with the invitation even
when Notifications cannot prepare transport. The existing authenticated
channel, template and guard reference identify the invitation guard. Provider
handoff retains the existing encryption, deduplication, and attempt policies.
The readiness check and persisted provider submission start serialize with
revocation. Revocation after a provider attempt has started cannot recall
it. SMS carries no credential or consent.

Private image storage uses durable reservations and cleanup due times.
Metadata changes and storage changes are separated at explicit transaction
boundaries so retries and crashes stay recoverable. Status controls public
reads of both business data and media. Public content edits require re-review.

Geographic references retain the accepted Region or fallback Country in
addition to City because the source importer can reparent a city. Fallback
requires an owner-entered administrative-area equivalent. Future booking
integration must pair provider removal and booking creation under the same
transactional locking protocol. [Tenant architecture](../architecture/tenants.md)
