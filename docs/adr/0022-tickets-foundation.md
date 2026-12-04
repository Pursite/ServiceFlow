# ADR 0022 — Informational support tickets and private attachments

**Status** Accepted for Tickets Foundation.

ServiceFlow needs a simple way for users to submit support concerns and for authorized staff to record review. The feature adds a Tickets domain in the modular monolith, using the existing Accounts identity and staff authorization. It keeps an append-only event chain and a minimal review interface in Django Admin. A future Backoffice can reuse the same permission-checked selectors and services.

Tickets owns no booking, tenant, payment, or accounting decisions. This decision supersedes prior proposals to connect Tickets to dispute holds, deposit freezing, or financial resolution. The existing Wallets dispute-release seam remains unchanged. Any future dispute product requires its own approved scope and authorization model.

Store sanitized attachment bytes in private filesystem storage and maintain the binding in PostgreSQL. A durable detached reservation protects against interruption between writing a file and committing a report. Recovery only reclaims detached reservations. Support approval or closure never conveys authorization to operate another domain.

See the [architecture](../architecture/tickets.md) and [operations runbook](../engineering/ticket-operations.md).
