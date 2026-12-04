# Tickets architecture

Tickets owns authenticated support reports, private attachments, and the history of platform review. Accounts owns the submitting identity and the existing public-session and Admin authentication paths. Future Backoffice can call the Tickets selectors and transition service with a current, authorized Accounts actor. It will own support personnel management and its own interface.

Ticket categories are informational. Tickets has no relationships or command calls to Tenants, Scheduling, Bookings, Payments, or Wallets. Filing or reviewing a report cannot authorize a refund, release or freeze deposits, change compensation or booking eligibility, or affect an appointment or a tenant. The PostgreSQL review queue operates independently of notification delivery. Support sees the report as submitted. The app does not fetch unrelated identity, appointment, or financial data.

```mermaid
erDiagram
    ACCOUNT_USER ||--o{ TICKET : submits
    ACCOUNT_USER ||--o{ TICKET_EVENT : acts
    ACCOUNT_USER ||--o{ TICKET_ATTACHMENT : uploads
    TICKET ||--|{ TICKET_EVENT : records
    TICKET o|--o| TICKET_ATTACHMENT : links
```

A Ticket starts open at revision 1. Authorized review moves it to revision 2 and closure to revision 3. Each revision has one event with the actor, authoritative PostgreSQL timestamp, and correlation ID. A transaction locks the current reviewer Account and Ticket, rechecks staff permissions and revision, and records the status and event together. PostgreSQL constrains categories, status and revision, content length, timestamps, attachment ownership, and the event chain. Submitted content, final attachment metadata, and prior events are protected from database mutation. Runtime roles should have data-operation privileges only. A migration owner or database administrator remains responsible for schema changes.

Submission locks the Account and stored public session before finalization. A versioned HMAC binds the actor and submission UUID to normalized terms and the original image digest, when present. PostgreSQL uniqueness and Account locking serialize finalization. Matching replays return the existing Ticket’s current projection. Retained fingerprint keys allow safe replay after rotation.

A private image reservation is committed before the file write. Only a locked detached reservation may be written or reclaimed. Submission links the stored object in the same transaction as the Ticket and initial event. PostgreSQL records the associated owner, generated reference and sanitized metadata. The filesystem holds only the resulting WebP. Users access the image through an owner-scoped endpoint. Staff need both Ticket view and attachment view permission through Admin. Only detached reservations can be reclaimed.

See the [API](../api/tickets.md), [operations runbook](../engineering/ticket-operations.md), and [ADR 0022](../adr/0022-tickets-foundation.md).
