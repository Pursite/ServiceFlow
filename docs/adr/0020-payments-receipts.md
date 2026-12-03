# ADR 0020 — Payments receipts and financial application

**Decision.** Payments owns initiation, gateway verification and receipt dispositions. Wallets remains the sole ledger authority. Store immutable accepted terms and original provider profile per attempt. Run provider I/O outside locked transactions. Require a verified server-side receipt before external issuance. Commit that receipt independently of Booking confirmation. For wallet checkout require one transaction containing proof, debit, confirmation, deposit reserve and disposition.

A definitive rejection of a genuinely paid Booking returns the exact verified principal as a typed personal-wallet credit. Duplicate callbacks reuse the original receipt. Independently verified extra funds follow their own disposition or enter reconciliation. Apply cancellation and rescheduling events to Wallets in the same Booking transaction when the Booking is Payments-backed.

This decision extends provider privacy and dependency inversion from [ADR 0018](0018-modular-external-providers.md), the Wallets ledger from [ADR 0019](0019-wallets-financial-ledger.md), and supersedes the earlier ten-minute maximum for new holds in [ADR 0017](0017-global-booking-occupancy.md). Historical deadlines and financial evidence are preserved.
