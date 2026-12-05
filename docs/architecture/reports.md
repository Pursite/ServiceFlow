# Reports architecture

Reports owns read-only projections over Bookings, Payments, Wallets, Tenants, Scheduling, Catalog, Accounts and Tickets. PostgreSQL supplies source data and evaluation time. The application stores no report copies or read-activity records. See [metric definitions and SQL](../engineering/reporting-queries.md).

## Scope

| Reader | Projection |
| --- | --- |
| Customer | Own bookings, personal payments and personal wallet |
| Provider | Assigned appointments in a specified tenant context |
| Tenant manager | Operational data for their existing staff scope |
| Tenant owner | Authorized tenant operations and owner-only wallet and payment data |
| Support | A ticket's submitting customer or a selected tenant, through an elevated session. Own authored response performance. |
| Site owner | Support response performance and underlying conversation history, through the configured owner session |

Filters narrow these scopes. Each selector starts from a scoped queryset before grouping or pagination. Public financial summaries use a short repeatable-read, read-only snapshot. Case investigation and support history validate a current grant and privileged session. They write no readership or access records. Source models remain owned by their current applications.

```mermaid
erDiagram
    ACCOUNT ||--o{ MEMBERSHIP : holds
    TENANT ||--o{ MEMBERSHIP : includes
    MEMBERSHIP ||--o| STAFF_PROFILE : has
    STAFF_PROFILE ||--o| SCHEDULING_POLICY : configures
    TENANT ||--o{ SERVICE : owns
    SERVICE ||--o{ STAFF_SERVICE : offered_as
    STAFF_PROFILE ||--o{ STAFF_SERVICE : offers
    ACCOUNT ||--o{ BOOKING : participates
    TENANT ||--o{ BOOKING : hosts
    BOOKING ||--|{ BOOKING_ITEM : snapshots
    BOOKING ||--|{ BOOKING_EVENT : records
    ACCOUNT o|--|| WALLET : personal_owner
    TENANT o|--|| WALLET : tenant_owner
    WALLET ||--o{ WALLET_OPERATION : records
    WALLET_OPERATION ||--o| JOURNAL_ENTRY : seals
    JOURNAL_ENTRY ||--|{ LEDGER_POSTING : contains
    LEDGER_ACCOUNT ||--o{ LEDGER_POSTING : posts
    BOOKING ||--o| DEPOSIT_RESERVATION : reserves
    DEPOSIT_RESERVATION ||--o| COMPENSATION_OBLIGATION : supports
    PAYMENT_INTENT ||--o{ PAYMENT_ATTEMPT : attempts
    PAYMENT_ATTEMPT ||--o| PAYMENT_RECEIPT : verifies
    PAYMENT_RECEIPT ||--o| PAYMENT_APPLICATION : applies
    PAYMENT_APPLICATION o|--|| WALLET_OPERATION : substantiates
    ACCOUNT ||--o{ TICKET : submits
    TICKET ||--o{ TICKET_MESSAGE : contains
    TICKET ||--|{ TICKET_EVENT : audits
    ACCOUNT ||--o{ TICKET_MESSAGE : authors
```

Booking composite FKs bind tenant, staff and provider. An offering belongs to the staff profile and service within that tenant. Membership records the permanent owner. Each JournalEntry belongs to exactly one WalletOperation. A WalletOperation has zero or one JournalEntry. Rescheduling and unilateral customer cancellation can retain a typed operation without creating postings. Operations that move money require a sealed, balanced journal under the existing PostgreSQL integrity rules. Receipt applications bind a verified attempt to a single economic disposition and matching operation. Protected source relationships preserve operational and financial history. The wallet ownership XOR and PostgreSQL wallet-account foreign keys keep personal and tenant funds distinct. Service labels and prices come from appointment-time snapshots.

The [API guide](../api/reports.md) describes the contract. The [support authorization guide](../engineering/support-authorization.md) describes the Backoffice authorization boundary.
