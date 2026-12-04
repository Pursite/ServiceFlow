# Tickets architecture

Tickets owns authenticated support reports, private attachments, and the history of platform review. Accounts owns the submitting identity and the public-session and separately elevated support authentication paths. Future Backoffice can call the Tickets selectors and transition service with a current, authorized Accounts actor. It will own support personnel management and its own interface.

Ticket categories are informational. Tickets has no relationships or command calls to Tenants, Scheduling, Bookings, Payments, or Wallets. Filing or reviewing a report cannot authorize a refund, release or freeze deposits, change compensation or booking eligibility, or affect an appointment or a tenant. The PostgreSQL review queue operates independently of notification delivery. Support sees the report as submitted. The separately authorized read-only investigation interface in Reports scopes each related customer or tenant lookup to the case.

```mermaid
erDiagram
    ACCOUNT_USER ||--o{ TICKET : submits
    ACCOUNT_USER o|--o{ TICKET_EVENT : acts
    ACCOUNT_USER ||--o{ TICKET_MESSAGE : authors
    ACCOUNT_USER ||--o{ TICKET_ATTACHMENT : uploads
    TICKET ||--|{ TICKET_EVENT : records
    TICKET ||--o{ TICKET_MESSAGE : contains
    TICKET o|--o| TICKET_ATTACHMENT : links
```

A Ticket starts open at revision 1. Review advances it to revision 2. Human closure can occur from OPEN or IN_REVIEW. System closure records the first reached support-response deadline. Each lifecycle revision has one event, with a human actor when applicable, a PostgreSQL timestamp and correlation ID. The reply transaction locks the current Account and sessions before taking the Ticket lock. PostgreSQL constrains status, revision, message activity, attachment ownership and the event chain. Submitted content, final attachment metadata, messages and lifecycle history are immutable. Runtime roles retain data-operation privileges. The migration owner owns schema changes.

Submission locks the Account and stored public session before finalization. A versioned HMAC binds the actor and submission UUID to normalized terms and the original image digest, when present. PostgreSQL uniqueness and Account locking serialize finalization. Matching replays return the existing Ticket’s current projection. Retained fingerprint keys allow safe replay after rotation.

A private image reservation is committed before the file write. Only a locked detached reservation may be written or reclaimed. Submission links the stored object in the same transaction as the Ticket and initial event. PostgreSQL records the associated owner, generated reference and sanitized metadata. The filesystem holds only the resulting WebP. Users access the image through an owner-scoped endpoint. Support access requires a current grant and privileged session through the dedicated attachment endpoint. The site owner retains private inspection access. Only detached reservations can be reclaimed.

See the [API](../api/tickets.md), [operations runbook](../engineering/ticket-operations.md), and [ADR 0022](../adr/0022-tickets-foundation.md).

See [conversations and review deadlines](../architecture/ticket-conversations.md).
