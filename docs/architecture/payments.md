# Payments architecture

Payments owns gateway processing, accepted payment terms, and receipt dispositions. Bookings owns occupancy and lifecycle. Wallets owns every ledger posting. The same PostgreSQL database joins these domains and makes financial application atomic. [ADR 0020](../adr/0020-payments-receipts.md)

```mermaid
erDiagram
    USER ||--o{ PAYMENT_INTENT : payer
    TENANT o|--o{ PAYMENT_INTENT : business
    WALLET o|--o{ PAYMENT_INTENT : funding_target
    BOOKING o|--o| PAYMENT_INTENT : deposit_target
    PAYMENT_INTENT ||--o{ PAYMENT_ATTEMPT : attempts
    PAYMENT_ATTEMPT ||--o{ PAYMENT_EVENT : audit
    PAYMENT_ATTEMPT ||--o{ PAYMENT_CALLBACK : signals
    PAYMENT_ATTEMPT ||--o{ RECONCILIATION_CASE : exceptions
    PAYMENT_ATTEMPT ||--o| PAYMENT_RECEIPT : verifies
    PAYMENT_RECEIPT ||--o| PAYMENT_APPLICATION : disposition
    PAYMENT_RECEIPT ||--o| FUNDING_EVIDENCE : source
    PAYMENT_APPLICATION ||--|| WALLET_OPERATION : applies
    PAYMENT_APPLICATION ||--o| PAYMENT_NOTICE_INTENT : publishes
    WALLET_OPERATION ||--o| JOURNAL_ENTRY : posts
    JOURNAL_ENTRY ||--|{ LEDGER_POSTING : balances
```

## Verification and application

1. An authenticated command records accepted terms and an idempotency key before submitting a request. One unresolved attempt is allowed per intent. An observed pending or uncertain outcome keeps that attempt recoverable.
2. A dedicated worker claims the attempt in PostgreSQL. Provider I/O runs after the claim commits. The result is checked against the pinned provider, authority, amount, unit and merchant. A browser return and a provider status inquiry can signal verification.
3. An external receipt commits before local application. The local wallet method has a single commit containing receipt, debit, confirmed Booking, reservation and disposition. The database rejects orphan local receipts.
4. A single immutable disposition links the receipt to its Wallets operation. A verified Booking payment that definitively cannot confirm returns the exact principal to the customer's personal wallet. A second verified top-up for the same intent remains in reconciliation with its original verified amount and target.
5. The ledger, Booking event, application and notice intent commit together. The existing Booking and Wallets notices own confirmation, refunds and compensation. Payments notifies for applied top-ups and alternative credits.

```mermaid
flowchart LR
    C[Created] --> I[Initiating]
    I --> U[Unknown]
    I --> A[Awaiting customer]
    I --> F[Definitive failure]
    A --> V[Awaiting verification]
    V --> U
    U --> V
    A --> R[Verified receipt]
    V --> R
    R --> P[Applied to original purpose]
    R --> B[Booking principal credited to personal wallet]
    R --> E[Durable reconciliation]
    E --> P
    E --> B
```

Top-ups range from 100,000 to 10,000,000 TOMAN per operation. The deposit equals `10 * ((total_tomans * 10 + 999) // 1000)`; provider-side entitlement substitutes 12. New evidence must match the exact deposit. Historical legitimate refunds use the actual recorded deposit. Gateway fees are platform costs and the verified principal stays whole. The gateway adapter owns exact conversion to its documented monetary unit.

For a 1,000,000 TOMAN appointment, Wallet checkout debits the personal funded account by 100,000 and credits the tenant reserved account. Gateway checkout uses external clearing as the debit. Late verified gateway funds debit clearing and credit the customer's personal wallet. Provider cancellation debits tenant reserved funds and credits the customer wallet by 100,000. It also debits the customer receivable and credits the tenant payable by 20,000. Manual compensation settlement charges unrestricted tenant funds, credits the customer, and clears both the receivable and liability.

## Occupancy and timing

New holds expire at the earlier of twelve elapsed minutes or the original preparation start. Historical expirations are immutable. Checkout never extends a hold. Scheduling classifies candidate buffered occupancy as available, held, booked or generically unavailable, while preserving the original available-starts list. Customer, cross-role and cross-tenant conflicts remain private.

A verified gateway payment window must fit the remaining hold, including a 30-second final application budget. Selection and measured initiation share the rest of the original two-minute design margin. Recheck before submission and before making the redirect available. Keep the provider reference if initiation succeeded too late to offer the redirect. ZarinPal direct Booking checkout is unavailable while no documented session bound is implemented. Its top-up flow is independently configurable. [ZarinPal adapter](../engineering/zarinpal-adapter.md)

Booking transactions acquire the shared medical lock, sorted users, session, Tenant, Memberships, scheduling and Catalog state, Booking, Payment intent/attempt/receipt, sorted Wallets and ledger accounts, reservation or obligation, then notice records. A verification transaction locks its attempt in isolation and commits before application. Use the PostgreSQL clock after lock waits. Gateway I/O never runs under business locks.

Permanent ownership keeps funding and compensation authority bound to the same legal principal. A financial restriction blocks new admission and confirmation. Existing appointments remain serviceable. Pending verified receipts remain eligible for their policy-approved disposition. [Tenant ownership](../adr/0021-permanent-tenant-ownership.md) · [Wallets architecture](wallets.md)

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.
