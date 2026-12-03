# Notifications architecture

Notifications owns external submission, route selection, encrypted delivery
storage, retries, and transport outcomes. Accounts, Tenants, and Bookings use
typed contracts, application services, and read projections. Each domain owns
its eligibility checks and final delivery guard. Scheduling reads occupancy
through Bookings.

## Selection and delivery

Django validates environment configuration at startup. The code-owned registry
has one default profile per channel and up to four additional retained profiles.
Selecting a default checks its channel, destination or market, logical template,
and locale where applicable. A retained profile can only resolve a stored route.
The delivery and channel switches suspend their respective work.

The adapter converts a typed message into the provider's request and classifies
the provider response. Template preparation runs locally before encryption and
keeps the original message identity and destination. The dispatched task
contains a UUID. The worker claims and authenticates the envelope, resolves
the exact profile, runs the owning domain guard, and commits the attempt start
before external I/O. It sends the original prepared payload.

A missing or unsupported route defers within the delivery deadline and records
no attempt. Definitive transient rejection follows the bounded retry policy.
An unknown submission can retry only under its original route, UUID, payload,
and unexpired idempotency guarantee. Accepted means the transport accepted the
submission. It is not proof of receipt by the customer. Booking email fallback
requires conclusive proof that the original SMS never began submission.

## Stored identity and compatibility

New route tokens use `<family>:<32 lowercase hexadecimal characters>`. The
token suffix is the first 128 bits of a SHA-256 digest over the versioned,
canonical operational identity. The identity covers the provider account or
principal, sender, endpoint and TLS identity, and material capability,
template, or idempotency scope. Credential secrets and timeout tuning are excluded.
Old tokens remain bound to their original configuration. A bare legacy route
requires an explicit, verified same-family pin. The app preserves stored
delivery and attempt routes.

Envelope version 1 authenticates the exact stored token and seals its typed
transport payload. Fingerprint version 2 binds canonical logical content before
vendor preparation. Durable replay is checked before default selection and
survives delivery cleanup. Version 1 fingerprints retain their original
algorithm and can be verified against the fixed historical route names for
their channel. Preserve earlier HMAC keys for their existing retention policy.

Coordinate deployment and rollback across producers and workers. See the
[adapter and switching guide](../engineering/notification-provider-adapters.md)
and [delivery settings](../engineering/authentication-delivery.md).

## Financial notices

Wallets persists typed, localized intents for refunds, compensation, reminders,
overdue restrictions, settlement, and removal of the restriction. External
Wallets notices use verified email and the encrypted outbox. The final Wallets
guard rechecks ownership, recipient verification, and the reminder window
before submission. See [wallet operations](../engineering/wallet-operations.md).

See the [Payments architecture](../architecture/payments.md) for the current checkout, funding, and production activation boundary.
