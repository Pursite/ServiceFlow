# ADR 0008 Password-first authentication and verified recovery contacts

## Decision

An email can identify a permanent account for password login before ownership
has been verified. Email/password signup commits the user before establishing
FullSession. Login requires an active, non-retired public owner and a usable
password. Staff keep username authentication on the separate Admin host.

A signed-in password holder may edit their email by supplying the current
password. A real change clears the verified timestamp. Ordinary password
change also uses the current password. The existing verified-phone proof for
Set Password and the two-part authorization for phone changes still apply.
Identity and credential changes advance the account security version and
invalidate stale sessions. The current session rotates after commit.

A user may independently opt in to mailbox verification in Account Security.
Issuance requires their current password, and redemption requires the same
authenticated session, destination, purpose, and account version. The
verified timestamp is set only by acknowledged redemption. Delivery provider
configuration is outside the password signup and login paths.

Forgot Password lets the user choose Email or Phone. Each route requires its
previously verified contact, returns a generic initiation receipt, and uses
a purpose-bound OTP to issue a short-lived reset proof. The password update and
proof consumption commit together, revoke previous sessions, and leave the
browser anonymous. The Login/Signup phone flag and Phone Recovery
configuration are independent.

## Consequences

Someone with access to an unverified inbox cannot reset the password for an
account another person created with that address. A user with neither a
verified email nor a verified phone cannot securely self-recover a forgotten
password. Users can address that gap while signed in by verifying an email
or adding a verified phone. Permanent accounts cannot be automatically
reclaimed. Recovery using verified destinations still depends on the security
of the mailbox and phone number.

Accounts migration 0004 extends the existing constraints for a permanent
unverified email, a runtime email ownership receipt, and channel-specific
reset proofs. It has no data backfill. Legacy reservations keep their
expiration and reclaim rules. Coordinate the API, worker, and frontend
rollout because newer signup responses and reset proof requests supersede
the older wire contract. A restored old constraint cannot represent users
created under the new policy.

See the [API contract](../api/accounts.md), [delivery runbook](../engineering/authentication-delivery.md),
and [Redis and Notifications ADR](0006-redis-otp-and-notifications.md).
