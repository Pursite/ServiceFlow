# ADR 0018 Modular external providers

## Decision

Use the Adapter Pattern and Dependency Inversion within the Modular Monolith.
Business applications depend on the Notifications application interface, typed
logical messages, and delivery status projections. Code-owned adapters handle
vendor authentication, endpoints, template IDs, payloads, and outcomes.
Domain guards remain in their originating applications.

Use an explicit allowlisted registry and typed configuration loaded by Django.
One environment-selected default per channel handles new deliveries. Retained
profiles resolve existing deliveries. Production accepts only registered
production routes. Development and tests use non-network delivery adapters.

Bind a delivery and every attempt to a versioned, canonical operational route
identity. Changing the provider account, principal, sender, endpoint, or idempotency scope
creates a new identity. A credential rotation for the same verified principal
can preserve its identity. Bare legacy routes need an explicit verified pin.
The encrypted outbox preserves its existing envelope format. Provider-neutral
v2 fingerprints support replay across switches, while existing v1 records
remain verifiable. Credentials and provider responses stay outside stored
route tokens and operational diagnostics.

## Consequences

The worker retains its durable submission boundary and same-route uncertain
retry policy. Booking fallback relies on proof that submission never began.
A future Iranian SMS integration needs a registered adapter, approved routing
and templates, and separate production approval.

A future Payments domain will own its own provider contracts, gateway
configuration, verification, reconciliation, and idempotency. It can reuse
the design decisions here and existing Django configuration utilities. The
protocols, outcomes, and retry policy stay separate from Notifications.

This decision extends the durable outbox and security boundaries of
[ADR 0006](0006-redis-otp-and-notifications.md). See the
[Notifications architecture](../architecture/notifications.md) and
[future Payments integration](../architecture/payment-provider-integration.md).
