# Future Payments provider integration

This document defines the boundary for a future Payments design. ServiceFlow
currently exposes a protected Booking confirmation seam that fails closed
without an authoritative verified receipt. Checkout and financial settlement
remain out of scope.

## Provider ownership and immutable terms

Payments will own gateway contracts, a code-owned registry, provider-specific
adapters, and typed Django environment configuration. A gateway adapter owns
credentials, endpoint security, payloads, conversion, signatures, provider
identifiers, and result mapping. Bookings, Accounts, and Tenants consume
internal contracts and remain independent of gateway details.

Persist an internal attempt ID and immutable accepted terms before using a
gateway. Terms include booking reference, expected deposit, integer TOMAN
amount, gateway unit and conversion contract, and original route and
configuration identity. Persist authorized external references against that
attempt. A gateway switch affects new attempts. Verification and reconciliation
resolve the original configuration for old attempts. Rotate credentials in
place only when the verified principal and idempotency namespace stay the
same. Missing configuration leaves the attempt awaiting safe reconciliation.

Keep whole integer TOMAN throughout the domain. Convert to and from the
gateway's unit using the adapter's explicitly validated integer conversion.
Reject unsupported units, overflow, inexact values, or any mismatch with the
original terms. Amount, deposit, and settlement policy remain domain decisions.

## Callback, verification, and reconciliation

Treat browser redirects and their query or form parameters as untrusted
signals. They are never proof of payment. Bind inbound requests to a known
internal attempt and only use the configured gateway endpoint for outbound
verification. When a provider supports signed callbacks or webhooks, verify
the provider-specific signature over the required representation and apply
its replay rules. Deduplicate authenticated external event and transaction
references under the pinned route and account.

Verify the transaction server-to-server using the pinned gateway. Verify the
merchant, attempt binding, transaction identity, amount, unit, and status
before persisting a verified receipt. Keep gateway I/O outside domain database
locks. An unknown response or interrupted verification remains unresolved.
Retry creation only with the original idempotency guarantee. Reconcile
ambiguous or missing evidence through the original gateway and preserve
the attempt and receipt histories.

The verified receipt is the only input to the protected Booking confirmation
boundary. Future Payments persists verification before calling that boundary.
Booking reads the receipt locally, validates terms and booking safety, and
records confirmation or a durable reconciliation disposition. Retries reuse
the original receipt reference. Late or mismatched verification cannot revive
a released or expired booking.

The implementation of payment models, callbacks, checkout, wallet, and
settlement requires a separately approved Payments phase.

## Wallet posting boundary

Wallets supplies typed evidence consumption, posting, reservation, and
reconciliation services. Payments must verify external receipts before
providing evidence and orchestrate safe confirmation and its journal together.
Check tenant financial eligibility under the Booking tenant lock. A verified
receipt that cannot confirm remains a reconciliation case. Do not retry
with a new gateway or create synthetic funds in production. See
[Wallets architecture](wallets.md).
