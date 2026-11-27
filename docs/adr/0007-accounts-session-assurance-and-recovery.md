# ADR 0007 Accounts session assurance and password recovery

Superseded in part by [ADR 0008](0008-password-first-authentication.md). The
provisional registration and reclaim design below applies only to legacy
reservations. ADR 0008 defines current login, email editing, ownership verification,
and recovery eligibility.

## Decision

Use an anonymous database-backed session for provisional email registration.
The pending flow expires independently of the email reservation. Verification
and resend use the initiating browser session, CSRF, and durable rate budgets.
A successful Redis consume and acknowledged PostgreSQL activation permit a
full public session. Duplicate and ineligible starts have a generic response.
Mailbox reclaim replaces an unverified reservation with a new verified
account and never transfers the old account's data or password.

Keep Django username credentials for staff and verified email credentials for
public password login. Protected public routes require explicit full assurance
in addition to Django session validation. Administrative eligibility and
profile completion remain independent. Security changes advance the account
version and invalidate older sessions and proofs.

Allow recovery through verified email first. Verified phone recovery covers
accounts with a usable password and no verified email. Each channel has its
own OTP purpose and delivery template. The online receipt constraint is
extended by Accounts migration 0003. The legacy SQL OTP state and its
constraints retain their original purpose set.

Use the session row as the serialization point for competing anonymous
flow updates. An update preserves other purpose slots and rejects a newer
flow for the same purpose. The transaction that activates an account remains
separate from the one that promotes the browser session.

Bind OTPs to the specific flow or authenticated session, destination, use
case, and ownership snapshot. Preserve the original locale and authorization
deadline on resend. An exhausted or consumed predecessor cannot activate a
prepared replacement. Keep step-up proofs short-lived and one-time, and
invalidate them on security-version changes. Recovery changes the password
and revokes prior sessions without issuing a new session.

## Consequences

Pending registration cannot access authenticated routes. Browser loss can
require mailbox reclaim. Phone recovery inherits the trust and availability
risks of verified phone login. Losing Redis invalidates live challenges while
durable admissions protect rate budgets. No session is established when a
redemption commit is uncertain.

See [ADR 0006](0006-redis-otp-and-notifications.md) for the Redis epoch,
transactional outbox, and worker recovery rules.
