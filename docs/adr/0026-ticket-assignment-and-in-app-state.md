# ADR 0026 — Ticket assignment and in-app notification state

**Status** Accepted for Backoffice Foundation.

Tickets assigns cases to the least-loaded eligible accepting member,
excluding the submitter. The current grant revision and the independent
assignment revision protect scope and historical attribution. Assignment
runs after successful intake and can be recovered by existing maintenance.
Status and deadline rules remain with the ticket lifecycle.

This supersedes unassigned operational support access from ADR 0023.
Support reads the closed assigned conversation while sensitive investigation
and attachment access end at effective closure. Ticket unread state uses
current per-recipient acknowledgments derived from the domain records.
No persistent successful-read activity trail is introduced. See
[assignment and recovery](../engineering/ticket-assignment.md).
