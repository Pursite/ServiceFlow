# Wallets architecture

Wallets owns the internal TOMAN ledger, the balance projections, booking
deposit reservations, customer receivables, and tenant compensation liabilities.
Accounts owns identity and session assurance. Tenants owns encrypted payout
submissions and manual review. Bookings owns appointments and immutable
decisions. Notifications delivers guarded notices. Payments owns gateway verification, checkout, and funding orchestration. Bank settlement remains future work.

## Relationships

```mermaid
erDiagram
    USER o|--|| WALLET : personal
    TENANT o|--|| WALLET : business
    WALLET o|--o{ LEDGER_ACCOUNT : owns
    WALLET_OPERATION ||--o| JOURNAL_ENTRY : posts
    JOURNAL_ENTRY ||--|{ LEDGER_POSTING : contains
    LEDGER_ACCOUNT ||--o{ LEDGER_POSTING : receives
    FUNDING_EVIDENCE o|--o| WALLET_OPERATION : binds
    BOOKING_EVENT o|--o| WALLET_OPERATION : sources
    BOOKING ||--o| DEPOSIT_RESERVATION : reserves
    WALLET_OPERATION ||--o| DEPOSIT_RESERVATION : originates
    DEPOSIT_RESERVATION ||--o| COMPENSATION_OBLIGATION : incurs
    WALLET_OPERATION ||--o{ WALLET_NOTICE_INTENT : emits
    TENANT ||--o| TENANT_PAYOUT_ACCOUNT : submits
    TENANT_PAYOUT_ACCOUNT ||--o{ TENANT_PAYOUT_REVIEW_AUDIT : records
```

A User and a Tenant each have one wallet. PostgreSQL provisions owners and
their corresponding accounts with zero balances, including from bulk inserts.
Personal wallets and each tenant remain independent. Owner deactivation and
tenant archival retain financial history. The database permits an unused zero
wallet to cascade only when removing its parent.

## Accounts and postings

Personal funds, tenant unreserved funds, tenant deposits, and tenant compensation
payable are credit-normal. Customer compensation receivable and platform
external clearing are debit-normal. Amounts are whole TOMAN. Positive account
balances have a technical upper bound of 9,000,000,000,000,000 TOMAN. PostgreSQL
uses exact numeric intermediate arithmetic. API money is a decimal string.

| Operation | Debits | Credits |
| --- | --- | --- |
| Future verified gateway deposit | External clearing | Tenant reserved funds |
| Future wallet-paid deposit | Customer funds | Tenant reserved funds |
| Deposit release | Tenant reserved funds | Tenant unreserved funds |
| Mutual cancellation | Tenant reserved funds | Customer funds |
| Provider cancellation | Tenant reserved funds and customer compensation receivable | Customer funds and tenant compensation payable |
| Future tenant top-up | External clearing | Tenant unreserved funds |
| Manual compensation settlement | Tenant unreserved funds and tenant compensation payable | Customer funds and customer compensation receivable |

For a 1,000,000 TOMAN booking with a 100,000 deposit, provider cancellation
refunds the deposit from its reservation and posts a separate 20,000
receivable and payable. A tenant with zero unreserved funds has a net
balance of −20,000 after the refund. A later 100,000 funding operation raises
unreserved funds while leaving compensation unpaid. The owner's full
settlement credits the customer 20,000, clears the liability and receivable,
and leaves 80,000 unreserved at the tenant.

Each posting transaction writes a typed operation, seals the balanced journal,
and updates account projections atomically. PostgreSQL checks posting accounts,
sides, amounts, source linkage, and journal balance at commit. Unique evidence,
event, operation, and request identifiers prevent duplicates. Posted history
rejects mutation and TRUNCATE. Correcting a financial record requires a separately
authorized compensating entry. Reconciliation compares projections with postings,
open reservations, and outstanding receivables and payables.

## Financial policy

The integer formula for rounding a percentage upward to the nearest 10 TOMAN
is `10 * ((total * percentage + 999) // 1000)`. Future funding accepts
100,000–10,000,000 TOMAN per operation. The existing Booking minimum stays at
10 TOMAN. The deposit uses 10%, and provider-side cancellation entitlement uses
12%. Refund the original paid deposit and assess any positive difference.
When trustworthy historical evidence exceeds the computed entitlement the
refund preserves the paid deposit, extra compensation is zero, and reconciliation
reports the difference.

A confirmed funded deposit belongs to the tenant and stays locked until 72
elapsed hours after the latest accepted customer-visible end. Release changes
only ledger classification. Rescheduling retains the deposit and changes the
deadline. Unilateral customer cancellation preserves that deadline and the
tenant entitlement. Mutual cancellation returns the exact deposit. Authorized
provider or recovery cancellation returns the exact deposit and records the
extra obligation together. Release eligibility conveys no attendance result.

Tenant funded balance is unreserved plus reserved cash. Outstanding compensation
reduces net balance and commits up to the available unreserved cash. The
withdrawal ceiling also needs an effective payout approval and current financial
eligibility. Only unreserved funded cash can settle compensation. Owners may
choose any individual obligation they can cover in full, including overdue
obligations. Funding does not settle it. Customer receivables never contribute
to spendable funds. Customer wallets are non-withdrawable.

At exactly 48 elapsed hours after cancellation, an unpaid positive obligation
restricts new availability, holds, and confirmation for its tenant. The indexed
PostgreSQL predicate is evaluated using the database clock independent of
maintenance. Settling all overdue obligations automatically removes the
financial restriction. Overall publication and provider eligibility still
apply. Existing confirmed appointments, occupancy, cancellation, rescheduling,
history, onboarding and owner debt resolution keep their existing paths.

The tenant row serializes booking admission, financial assessment, and settlement.
Booking keeps its lock ordering before Wallets locks. Financial writers lock
wallets and accounts in stable order. No gateway or notification transport runs
inside those transactions.

## Payments and support boundaries

A Booking event identifies a disposition. Payments supplies verified funding evidence for supported checkout and top-up flows. Confirmation and the ledger reservation commit together. Eligible verified funds that cannot complete a Booking are credited through the authorized alternative disposition. Production activation remains separately controlled. Wallets has no bank withdrawal or settlement execution.

[Tickets](tickets.md) accepts informational reports. Support activity never changes Wallets records or the deposit release policy. The existing dispute-release seam has no Tickets integration.

See the [Wallets API](../api/wallets.md), [operations runbook](../engineering/wallet-operations.md),
and [ADR 0019](../adr/0019-wallets-financial-ledger.md).

See the [Payments architecture](../architecture/payments.md) for the current checkout, funding, and production activation boundary.

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.
