# Bookings API

All endpoints are under `/api/v1/`. The API uses full public sessions, CSRF on writes and no-store responses. Every command takes a UUID `Idempotency-Key`. Commands on an existing appointment also need its quoted `If-Match` revision. Exact replay returns current authorized data. Appointment timestamps are UTC on output. Absolute input timestamps require an explicit offset and minute precision.

| Method and path | Contract |
|---|---|
| `POST tenants/{tenant}/providers/{provider}/holds/` | Completed-profile customer. Send `starts_at` and `offerings: [{id, configuration_revision}]` in accepted service order. Returns `201` with appointment detail and ETag, or `200` on replay. Production holds are gated. |
| `GET bookings/me/customer/` | Own history across tenants, including effective live holds. |
| `GET bookings/me/provider/` | Own confirmed or previously confirmed appointments across workspaces. Includes optional `customer_name`. |
| `GET bookings/{booking}/` | Participant-only detail with original/current times, lifecycle state, derived phase, accepted ordered services, string TOMAN totals, available actions, and ETag. |
| `GET tenants/{tenant}/bookings/` | Scoped business summary. Includes provider, time, state, revision, and possible recovery action. |
| `POST bookings/{booking}/release/` | Hold customer. Empty JSON object. |
| `POST bookings/{booking}/cancel/` | Actual participant. Empty JSON object. |
| `GET bookings/{booking}/change-requests/` | Participant request history, newest first. |
| `POST bookings/{booking}/change-requests/` | `type: CANCEL` or `RESCHEDULE`, optional `reason`, and `proposed_starts_at` for rescheduling only. Returns `201` or `200` on replay. |
| `POST bookings/{booking}/change-requests/{request}/decision/` | Counterparty. Send `decision: ACCEPT` or `REJECT`. |
| `POST bookings/{booking}/change-requests/{request}/withdraw/` | Proposer. Empty JSON object. |
| `POST tenants/{tenant}/bookings/{booking}/recovery-cancellation/` | Independent eligible owner when the assigned provider account is ineligible. Empty JSON object. Returns a summary. |

The assigned provider receives the optional `customer_name` in eligible
participant details and history. It reflects the current Account name.
Provider access requires past or present confirmation. Management summaries,
customer responses, and unconfirmed preview holds omit the field.
The `request` action is offered only when no live change request is pending.

Ordinary booking commands return `200` with the updated booking or request and its latest revision. Booking list filters are `view=upcoming|past|held|expired|cancelled`, `state`, `provider`, and `from`/`to` as a pair of local Gregorian dates. The range is half-open and at most 90 days. The default shows the next 30 days including ongoing appointments. The past view defaults to the preceding 30 days. All lists use opaque cursors and pages of 25.

Errors have stable localized codes. Scope violations use `404 not_found`. A stale write returns `412 stale_revision`, and a missing revision returns `428 revision_required`. `409 booking_time_unavailable` is generic across providers, customers, and tenants. Other conflicts cover eligibility requirements, quotas, expiry, a pending request, and the preparation cutoff. Rate limits use `429` and a retry interval when applicable. Disabled preview admission or an unavailable authority uses `503`. The [Scheduling API](scheduling.md) remains advisory and advertises preview hold capability.

Staff recovery uses a permissioned Django Admin POST at `/admin/bookings/booking/{booking}/resolve-provider/` with CSRF and form fields `revision` and `idempotency_key`. The service rechecks the disabled provider and absence of an independent eligible owner. The staff projection contains the booking ID, state, and revision.
