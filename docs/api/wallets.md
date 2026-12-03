# Wallets API

Wallet routes require a full assurance session. Unsafe methods require CSRF.
Financial responses are private and noncacheable. All monetary values are whole
TOMAN decimal strings. Deadlines are absolute UTC instants.

| Method and path | Access and result |
| --- | --- |
| GET `/api/v1/wallets/me/` | Own funded and spendable balances and unpaid compensation receivable. |
| GET `/api/v1/wallets/me/{transactions,compensations,notices}/` | Own cursor-paginated history, obligations, and in-app notices. |
| GET `/api/v1/tenants/{tenant_id}/wallet/` | Current owner only. Funded, reserved, unreserved, committed, available, outstanding, unfunded, and signed net balances. Includes restriction status, earliest unpaid deadline, effective payout status and future withdrawal ceiling. |
| GET `/api/v1/tenants/{tenant_id}/wallet/{transactions,compensations,notices}/` | Current owner only. Scoped cursor pages, including archived or suspended tenant debt. |
| POST `/api/v1/tenants/{tenant_id}/wallet/compensations/{id}/settle/` | Current owner only. Empty JSON object, quoted `If-Match` and UUID `Idempotency-Key`. Returns immutable operation, amount, settlement instant, and revision. |
| GET, PUT `/api/v1/tenants/{tenant_id}/payout-account/` | Current owner only. PUT accepts only `sheba` with quoted `If-Match`, initially `"0"`. Returns a masked value, effective status, revision and review times. |

Cursor pages default to 25 and cap at 100. Obligations report `UNPAID`,
`OVERDUE` or `SETTLED` against the server clock. Availability and new hold
requests use the generic `booking_admission_unavailable` error when overdue
compensation restricts booking. Public routes expose no financial balances,
debt, bank information, or particular reasons behind unavailable booking.

Scoped missing resources return 404. Missing revision returns 428 and stale
revision returns 412. Insufficient eligible cash, incompatible request replay,
and invalid financial state return 409. Unavailable financial assurance or
payout encryption returns 503. Stable errors are localized in Persian and
English. The payout reviewer uses a separate permissioned Django Admin screen.

There are no public credit, checkout, funding confirmation, transfer or bank
withdrawal endpoints.
