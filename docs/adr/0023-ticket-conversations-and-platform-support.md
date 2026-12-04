# ADR 0023 — Ticket conversations and platform support

**Status** Accepted.

TicketMessage stores immutable replies with server-derived authorship. The submitted description remains on Ticket. Serialize reply, closure and extension using one Ticket row lock. After the latest support reply, the default deadline is three elapsed hours. An authorized extension keeps the same anchor and allows up to twenty-four hours. Reads calculate the effective state. Retained lifecycle records distinguish human and system closure.

Reserve Django Admin for the configured site owner. Platform support uses an independent grant and a short support session, elevated from Accounts using a fresh password and verified-email code. The support API owns ticket operations and scoped investigation. Retain security history and actual domain events. Successful resource reads have no separate activity records. Signed case context binds the target to a session without adding a database record.

This supersedes the temporary Ticket Admin support workflow in [ADR 0022](0022-tickets-foundation.md). That decision's private media and financial independence remain in effect. See the [support guide](../engineering/support-authorization.md).
