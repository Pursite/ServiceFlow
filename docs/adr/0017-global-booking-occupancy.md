# ADR 0017 Global Booking occupancy

Use two participant occupancy rows per booking. One immediate GiST exclusion compares physical intervals for the global user across both roles. A separate exclusion compares customer-visible intervals padded by 30 minutes only among customer appointments. This handles cross-tenant conflicts and preserves the distinct meanings of provider buffers and customer separation. Deferred checks tie both rows and immutable item snapshots to their booking at commit.

Temporary holds reserve capacity and expire from an authoritative database clock. Use account and Booking row locks to expire and revalidate under concurrency, with a bounded maintenance command for cleanup. The ledger-independent verified receipt boundary reports either confirmation or reconciliation. Production hold creation stays gated until Payments can complete checkout.

Bilateral rescheduling changes placement in the same booking and uses its accepted commercial terms. The proposed time is advisory until acceptance, when the old and new occupancy transition atomically. Elapsed appointments remain confirmed history without a fulfillment assertion. [Architecture](../architecture/bookings.md) · [API](../api/bookings.md)
