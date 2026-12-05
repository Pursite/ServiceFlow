# Backoffice architecture

Backoffice is the same-origin workspace at `/backoffice/` for the configured
site owner and elevated platform support. The React route branch loads its own
layout, screens and request lifecycle. Django composes explicit projections
and forwards commands to the authorized domain. The application stores no
duplicate operational records.

| Location | Responsibility |
| --- | --- |
| `apps/accounts/owner_auth.py` | Owner factor, replay fence, independent sessions and fresh authentication |
| `apps/accounts/support.py` | Existing support grant, verified email elevation, revocation and session binding |
| `apps/backoffice/session_api.py` and `authentication.py` | HTTP entry points, scoped cookie and capability policy |
| `apps/backoffice/commands.py` | Explicit owner action composition, fresh-factor checks and exact command replay |
| `apps/tickets/assignment.py` and `notices.py` | Assignment transaction, effective workload and acknowledgment |
| `apps/reports/platform.py` and `apps/backoffice/directories.py` | Current platform and support counts, authorized directories and records |
| `frontend/src/features/backoffice/` | Layout, role-specific sign-in, ticket workspace, management, performance and bounded refresh |

An Account has at most one owner factor and one support grant. A grant has at
most one assignment preference and can be referenced by many tickets. A Ticket
has zero or one current assignment and zero or more immutable assignment
events. The assigned grant revision binds current authority. The separate
assignment revision fences stale requests and signed contexts. The first event's
previous assignment is empty. Each subsequent event matches its predecessor
and the current pair matches the final event. The existing lifecycle revision
and events still govern Ticket status. A Ticket belongs to its original
Account and messages always keep their actual authors.

Each ticket has at most one customer acknowledgment row and at most one
current support acknowledgment row through the service. They store current
position with no successful-read history. A successful owner command stores
a keyed request fingerprint and the small safe response needed for replay
under current authorization. Authentication failures, grant history, actual
messages and domain mutations retain their existing audit boundaries.

## Metrics and scope

Accounts totals use the Accounts table and its public eligibility selector.
Tenant status counts use the Tenant table and publication uses the existing
publication selector. Booking confirmations and cancellations use events
within the reporting period. Upcoming bookings use currently confirmed
appointment starts after evaluation time. Active tickets use effective closure,
and unanswered means no accepted support reply. Potential reassignment is
included in unassigned workload. Support dashboard follow-up requires a
customer reply after the latest support reply. Approaching deadlines are
the next 30 elapsed minutes. Recent closures use the last seven Tehran dates.

Payment state counts concern non-synthetic attempts. Period flows follow the
existing Reports definitions for verification and application, with sealed
journal provenance. Current balances come from Wallets. Unsettled compensation
comes from open obligations, and restriction counts distinct tenants with
overdue unsettled obligations. Booked values describe appointments and do
not represent received revenue. Integer TOMAN values use decimal strings on
the wire.

Ordinary support sees effectively active assigned cases and may read the
assigned conversation after closure. Sensitive reads authorize within the
current transaction before disclosure. In-flight responses already authorized
may complete if a later grant or assignment change commits. Successful reads
are not individually retained, so historical disclosures cannot be completely
reconstructed. Admin remains a separate configured-owner surface with its
existing authentication and authorization.

See [Owner authentication](../engineering/owner-authentication.md),
[Ticket assignment](../engineering/ticket-assignment.md), and
[Backoffice API](../api/backoffice.md).
