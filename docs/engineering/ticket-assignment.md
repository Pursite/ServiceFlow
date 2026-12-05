# Ticket assignment and recovery

Ticket intake commits the Ticket, initial event and attached media before
a separate best-effort assignment transaction. PostgreSQL retains the ticket
if assignment is unavailable. A duplicate intake key replays the original
ticket. Assignment is active only with `PLATFORM_SUPPORT_ENABLED`. Support
operational APIs require an assignment with the current grant revision.
Feature disablement never falls back to unrestricted queue access.

The candidate query filters active, eligible Accounts with usable passwords,
verified permanent email, and active grants. An absent preference means
accepting tickets. Owner pause stops new assignments and retains the member's
valid work and session. The ticket submitter is excluded in both automatic and
manual selection. Staff can participate in their own ticket only as customers.

The workload subquery groups effectively active tickets by eligible grant
and matches the current grant revision. Candidate order is workload, oldest
last assignment event, then Account ID. Null last assignment sorts first.
The assignment and event indexes support the scoped query roots. This balances
workload at a database snapshot. Availability and workload can change after
that snapshot.

A transaction-scoped advisory lock serializes assignment choices. Take it
before Account and Grant locks, then lock the Ticket and recheck eligibility,
assignment revision and exact-deadline closure. Manual actions also verify the
current owner password and session in the transaction. Support mutations lock Account,
public session, Grant, support session and Ticket. Grant changes never acquire
the assignment advisory lock. Closure workers acquire only the Ticket lock.
An authority check held through response construction defines the sensitive
read boundary. Changing a grant or assigning away and back invalidates earlier
contexts and stale mutations.

Run `python backend/manage.py maintain_tickets --limit 100` through the
existing reviewed maintenance timer. It rotates overdue closure, detached
media reclamation and assignment. Candidates that cannot be assigned to
anyone, including a self-only grant, do not block assignable tickets.
Invalid assignments are moved to eligible members or cleared. Closed tickets
retain their history. Watch assignment changes and the owner unassigned queue
for persistent delays. Session expiration does not reassign work.

Reading, notification acknowledgment and assignment never update auto-close
deadlines. Active tickets close effectively at equality with the authoritative
deadline. The latest actual support reply starts three elapsed hours.
Extensions are bounded to 24 hours from that reply. The existing system event
captures delayed maintenance recording separately from the effective time.

## Reading the workload query

`workload()` starts from eligible grants and annotates each with a correlated
count. The inner Ticket query matches `assigned_grant_id` and
`assigned_grant_revision`, then includes OPEN and the not-yet-due subset of
IN_REVIEW. PostgreSQL uses the grant/revision prefix to constrain that count
before sorting candidates. The last-assignment subquery can use the separate
event index and stops at one row. The two query roots avoid multiplying a
ticket count by its assignment event history. With the advisory lock held,
the next assignment observes the previous committed assignment before
choosing a candidate.
