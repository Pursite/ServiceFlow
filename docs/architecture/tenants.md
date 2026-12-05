# Shared-schema Tenant foundation

Tenants owns the business boundary for private workspaces, memberships, staff
profiles, invitations and consent, business addresses, media, and publication.
Accounts continues to own users, verified identity, and sessions. Catalog owns
business categories and professions. Locations owns geographic references.
Notifications owns encrypted provider delivery. The tenant UUID is a stable
public identifier. Commercial roles live on Membership and grant no Django
Admin or Accounts privileges.

## Model relationships

Tenant combines the business profile and lifecycle. It has zero or one
BusinessLocation, a protected category, many members and invitations, and up to
six BusinessImage records. Membership uniquely relates Tenant and User, and
has one StaffProfile. The protected StaffProfession join preserves references
to deactivated professions. An Invitation has one inviter, optional protected
recipient and accepted-member references, and one or more delivery generations.
The first intent is written in the same transaction as the invitation.
Platform approval gates recipient visibility, consent, and SMS outbox
creation and submission. Authorized operators can prepare invitations before
approval. Approval and reapproval preserve the original seven-day lifetime.
Withdrawal hides unresolved invitations and stops new submissions. Accepted
memberships remain subject to the existing workspace and membership rules.
BusinessImage attaches one processed TenantMediaObject. Durable command
receipts handle replays. TenantAuditEvent records append-only business events
with server-generated correlation IDs and minimal metadata.

The database enforces membership uniqueness, at most one active owner, one
pending invitation per tenant/destination, unique delivery generations,
profession pairs, receipt keys, confirmed Iranian address shape, complete
profile values, valid state, six image positions, and at most one cover.
Services enforce the presence of an owner and complete geographic address,
cross-tenant FK consistency, lifecycle, and authorization. Current writes use
protected historical references. The supported removal operation deactivates
a member and retains the historical Membership and StaffProfile.

## Authorization and publication

| Capability | Owner | Manager | Employee |
| --- | --- | --- | --- |
| Edit business identity, category, mode, medical classification, submit and archive | Yes | — | — |
| Edit description, public contact, physical location, media | Yes | Yes | — |
| Invite, revoke and resend | Managers and employees | Employees only | — |
| Manage member lifecycle | Non-owners | Employees, when provider flag is off | Can leave when provider flag is off |
| Change role | Manager ↔ Employee | — | — |
| Edit professional name and biography | Team and self | Employees and self | Self |
| Assign professions or change provider eligibility | Yes | — | — |
| Access owner audit projection | Yes | — | — |

Every private read scopes from the current active membership. Action services
lock and recheck the stored public session, tenant state, current membership,
and scoped target. Nested IDs cannot select another tenant's data. Platform
moderation uses a separate permission and read-only Admin review screens.
Moderators approve, reject, suspend or restore through explicit state commands.
The public projection requires APPROVED at selection time. It exposes only
business details and non-identifying professional specializations. Account
identifiers, invitation records, and audit records remain private.

The owner owns one or more independent businesses. Starting a Team business
requires no other members. Solo-to-Team conversion preserves all rows. An
incomplete draft may revert to Solo before accepting other memberships, once
all active invitations are resolved. A completed Team cannot revert to Solo
in this release. Reactivation requires a newly accepted invitation and
preserves the member's historical identity. Explicit owner role changes
preserve eligibility and revoke invitations the changed role cannot support.

## Locks and Bookings obligation gate

Acquire relevant phone ownership advisory locks first in the existing Accounts
order, then Accounts user rows in primary-key order, session, tenant, and
scoped child rows. Geography follows the Locations Country → Region → City
lock order shared with the importer. Invitation revocation and consent use the
same tenant lock. Notification claims release their first delivery row lock
before acquiring domain locks for the authenticated invitation guard and
persisted submission start. Moderation, consent, and SMS eligibility
serialize on the Tenant row. Provider I/O occurs after that transaction.
Once a submission start commits, a subsequent moderation action cannot
recall the attempt. A queued delivery cancelled for lack of approval before
its first attempt can be replaced with a fresh delivery round for the same
pending invitation after reapproval. Attempted deliveries retain their
existing retry and uncertainty handling.
Media storage reserves independently, writes under its own row lock, then
reattaches in a new tenant-locked transaction.

Only the owner can set provider eligibility, which starts disabled even for
the owner. Profession and role changes grant no eligibility or availability.
Membership removal calls the same obligation gate. Manager removal and
departure require the provider flag to be disabled first. Account-security
revocation and platform moderation can still restrict access independently.

The Booking obligation gate protects live holds and confirmed appointments
through provider occupied end. It runs under Tenant and provider locks held by
disablement and deactivation commands. Archive checks tenant-wide obligations
under the Tenant lock shared by admission. Cross-tenant overlap uses the
global provider account. Elapsed appointments remain in confirmed history,
with attendance and settlement handled separately.
[Bookings architecture](bookings.md)

Return `409 provider_has_active_bookings` on conflict. Preserve the enabled
flag and existing bookings. A failure reading authoritative booking state is
a safe failure, never an empty result. No lifecycle transition automatically
cancels, refunds, or reassigns an appointment. Operational timezone, approved publication, schedule, capacity, and
service configuration remain separate prerequisites for admission.

## Provider service catalog integration

Catalog uses the existing transactional Tenant authorization and profile
scope. Active membership permits optional personal configuration even while
provider eligibility is disabled. An owner can change another active
eligible member's price or duration. Managers can inspect their own and
employee offerings. Provider removal remains a separate owner-authorized
operation with the fail-closed Booking release gate. Individual offering
deactivation retains the commercial history. All offerings use whole toman.
Business-local time uses the fixed IANA zone `Asia/Tehran`.

The public profession summary derives from providers who meet actual
Catalog visibility rules, including eligible Accounts user and at least one
active offering. [Catalog architecture](catalog.md#tenant-service-catalog)


An active eligible owner, approved current owner details, saved legal
classification, and a confirmed selectable Iranian address are required for
publication. Private business legal values are owned by Tenants and are
accessible to the owner and authorized platform reviewers. Accounts owns one
independent private identity record per owner. Invalidating that record
withdraws publication from each owned business pending review. Public business,
provider, and invitation surfaces use the same publication requirements.


## Medical businesses

The medical category adds an owner-selected facility type and declared
specialties. Staff assignments use existing roles and must fall within that
scope. Catalog retirement and profile classification edits withdraw affected
publications through an audited revision. Restoring a specialty does not
restore an approval. Production medical launch requires a separate credential,
facility, tariff, and privacy review. [ADR 0015](../adr/0015-iran-market-and-medical-appointments.md)

## Wallet and payout ownership

A business wallet belongs to the Tenant. Only its current owner can read
financial history or settle compensation. Tenants owns the encrypted payout
account and permissioned manual review. Approval remains effective only for the
submitted Sheba, authorized owner, and current approved owner identity.
Financial restriction and existing publication state are independent. See
[Wallets architecture](wallets.md).

An established owner Membership cannot be replaced or removed. See [ADR 0021](../adr/0021-permanent-tenant-ownership.md).

See [ticket conversations](../architecture/ticket-conversations.md) and [reporting and authorization](../architecture/reports.md) for the corresponding API, localization, and verification contracts.


Backoffice composes the existing moderation, owner identity and payout review
services under the configured owner's dedicated session. Decisions retain the
existing business rules and audit. See the [Backoffice architecture](backoffice.md).
