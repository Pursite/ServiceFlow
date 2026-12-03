# ADR 0019 Wallets and financial ledger

Wallets owns double-entry accounting in the existing ServiceFlow PostgreSQL
database. Financial authority stays in PostgreSQL under separated migration and
runtime permissions. Each User and Tenant has one independent wallet.
Account projections derive from append-only, sealed journals with typed source
and idempotency constraints. Gateway operations, banking execution, and external
verification belong to future Payments.

A funded booking deposit is locked for 72 elapsed hours from the latest
accepted customer-visible end. Accepted rescheduling preserves the deposit.
Mutual and provider-side cancellations return the actual deposit. Provider-side
cancellation assesses any positive extra compensation under the rounded 12%
entitlement. Tenants may carry debt. Receivables and funded customer cash remain
separate. Owners pay individual liabilities manually from unreserved cash.

At 48 elapsed hours, unpaid positive compensation limits new bookings in its
tenant until every overdue obligation is settled. Existing appointments remain
valid and serviceable. A six-hour owner reminder and overdue notice use guarded
durable intents. This decision supersedes the earlier assumption that overdue
compensation has no booking-admission effect and keeps Booking's independent
publication rules and historical event decisions.

Only future tenant withdrawals are eligible. Manual review binds natural-person
Iranian Sheba submissions to the current owner membership and approved owner
identity revision. Customers cannot withdraw or transfer funds.

See [Wallets architecture](../architecture/wallets.md) and
[ADR 0018 provider integration](0018-modular-external-providers.md).
