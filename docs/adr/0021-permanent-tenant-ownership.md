# ADR 0021 — Permanent tenant ownership

**Decision.** The active owner Membership established with a Tenant permanently binds the legal owner to that business. This applies to SOLO and TEAM. The existing unique active-owner constraint enforces the upper bound. PostgreSQL verifies owner existence at initial commit and guards the established owner's identity, role, status and removal. Neither Admin nor runtime SQL can transfer ownership.

An account can be disabled or retired while retaining ownership. This may leave owner-only actions unavailable until access is restored. Archival keeps financial and legal history. Existing authorized Booking recovery remains available under its existing checks. It confers no ownership, payout or financial permissions.

Manual payout review remains bound to the owner's approved identity revision. Identity and bank-detail changes can require a new review. Scope, evidence and authority for any future legal exception require separate approval.
