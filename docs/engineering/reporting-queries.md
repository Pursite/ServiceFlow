# Reporting query and code walkthrough

## Where code runs

`reports/api.py` validates filters, resolves the actor's scope and starts the database snapshot. `reports/selectors.py` calculates booking counts and breakdowns. `reports/financial.py` follows persisted receipts, applications and typed Wallet operations. `reports/performance.py` reads TicketMessage and TicketEvent. Serializers or explicit field allowlists define the response. `reports/support.py` validates a case context before invoking those readers.

`tickets/services.py` owns the reply transaction. It locks the Account and session, the current grant and support session when required, then the Ticket. An accepted reply inserts one TicketMessage. The original description remains on Ticket. Ticket owns many messages, and each author is an existing Account. Account retirement retains historical attribution. TicketEvent records retain actor and status transitions; a system close has no actor. The temporal projection holds latest message time, latest support reply time, hours and deadline. It is checked against immutable rows. Support grant is one row per Account, with many immutable grant events. Privileged sessions use Django's database Session table with a separate cookie and binding.

A support reply at 10:00 starts the deadline at 13:00. An extension to 12 hours uses the same 10:00 anchor and ends at 22:00. Repeating an extension keeps that deadline. A later support reply starts its own three-hour window. Customer messages preserve the deadline. The Ticket lock forces extension, reply and closure to see the last committed state. A read projects expiration from PostgreSQL time, while maintenance uses the partial deadline index to record it later. A late mutation commits the required closure before returning its conflict. Financial state is outside the Ticket transaction.

## Metric sources

| Metric | Timestamp and source |
| --- | --- |
| Confirmed | `Booking.confirmed_at`. Includes appointments cancelled after confirmation. |
| Trend and appointment cohort | Latest accepted `Booking.starts_at`, grouped in Tehran. Upcoming starts after evaluation time, in progress includes start and excludes end, past ends at or before evaluation, cancelled uses current state. |
| Cancellation activity and accepted reschedule | Immutable `BookingEvent.recorded_at`. Use the cancellation lifecycle kinds and `rescheduled`. The cancellation rate uses cancelled cohort appointments divided by all ever-confirmed cohort appointments. A zero denominator has no rate. |
| Unique and acquisition | Unique customers in the appointment cohort. For new and returning customers, the period cohort uses confirmation time and classifies each customer by the earliest confirmation in the same scope. |
| Staff and service frequency | Non-cancelled appointment cohort, one booking per staff and distinct booking/service pairs from BookingItem. Stable IDs group data. Historical snapshot labels and frozen booked value are used. |
| Verified and applied principal | `PaymentReceipt.verified_at` and `PaymentApplication.recorded_at`, respectively. Keep dispositions and wallet-versus-gateway method separate. |
| Failed and cancelled attempts | Immutable PaymentEvent timestamps. Pending and unknown are evaluated states of attempts created in the period. Verified-unapplied retains a verified attempt whose receipt lacks an application. |
| Wallet activity | Sealed WalletOperation `recorded_at`. Written principal follows verified applied funding. Booking-derived movements require the reservation's trusted checkout origin. Settlement follows its typed operation. |
| Compensation | Assessment time for new liabilities and receivables, settlement time for settlement, and current unsettled obligations for balances and restriction. |
| Current balances | Existing Wallets projections and the evaluation timestamp. Available funds account for reserved deposits and compensation commitments. |
| Support replies and answered tickets | Actual support messages by `created_at`, counted once per reply and distinctly by ticket. |
| First response | Earliest support message per ticket across all authors. Only its author receives attribution. Duration uses ticket opening to that message. |
| Manual closure | Human TicketEvent ending in CLOSED, filtered by event time and actor. System events receive no attribution. |

Only nonsynthetic verified Payments evidence contributes to real-money flows. Preview and unverified legacy sources cannot satisfy the checkout provenance predicate. Current balances describe the current accounting environment. Isolated test data may include synthetic accounting examples. Top-up funds the wallet once; a later wallet checkout is an internal transfer. Releasing a reservation reclassifies funds. Summing both sides of a journal reports turnover twice.

## ORM to SQL

The report starts from scoped Booking rows. A reduced version of the query in `booking_summary` is:

```python
appointments.aggregate(
    appointment_count=Count("pk"),
    cancelled=Count("pk", filter=Q(state=State.CANCELLED)),
)
```

PostgreSQL receives this SQL shape with the independently authorized tenant, staff and time predicates:

```sql
SELECT count(id), count(id) FILTER (WHERE state = 'CANCELLED')
FROM bookings_booking
WHERE tenant_id = $1 AND confirmed_at IS NOT NULL
  AND starts_at >= $2 AND starts_at < $3;
```

A booking with two items and three events would produce six rows if both one-to-many relations were joined before aggregation. Keep event counts rooted on BookingEvent and service counts rooted on BookingItem, restricting both by the authorized booking IDs. The financial selector uses PaymentApplication as the root, joins its single receipt, and sums the verified principal by disposition and payment method. Identical amounts from different receipts both count. Do not repair a multiplied join with a sum of distinct amounts.

`booking_tenant_history_idx`, `booking_staff_history_idx`, and the customer/provider history indexes support range queries. Payment payer and tenant indexes support intent scoping. Wallet operation and compensation indexes support current or period queries. Ticket messages use a ticket/timestamp/UUID index for history and a partial author/time index for support responses. Verify with PostgreSQL execution plans in isolation before introducing report-specific indexes.

The seeded PostgreSQL regression caps the tenant summary at 22 statements including the test client authentication and transaction wrapper. The scoped Booking filter used an index scan in the isolated execution plan. The fixture is a correctness and regression check, and production data volume requires separate measurement.
