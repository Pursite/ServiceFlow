# Reports and support investigation API

Public report routes require a full Accounts session and return private no-store responses. Support requires an additional elevated support session. Owner support performance uses the configured owner's authenticated session. Refer to [the support session guide](../engineering/support-authorization.md).

| Summary | History |
| --- | --- |
| `GET /api/v1/reports/me/customer/` | Append `history/` for personal booking, payment, wallet and compensation records |
| `GET /api/v1/reports/me/provider/?tenant_id={uuid}` | Append `history/` for assigned bookings |
| `GET /api/v1/tenants/{uuid}/reports/` | Append `history/` for operational booking history or owner-authorized financial history |

Use `period=weekly|monthly|yearly|custom`. Standard periods accept an optional ISO Gregorian `anchor`. Custom accepts `start` and exclusive `end`, up to 366 local dates. Customer requests accept optional `tenant_id`. That filter narrows linked activity. Current personal balances and unassociated personal top-ups remain separate from business activity. Tenant requests accept authorized `staff_id` and `service_id` filters for operational reports. Owner financial totals use the full authorized tenant scope.

Summaries return `period` with local dates and UTC bounds, `timezone`, `evaluated_at`, `data_scope`, `metrics`, `series`, `breakdowns`, and an optional `financial` section. Monetary values are decimal strings in TOMAN. History accepts `kind=bookings|payments|wallet|compensation` where authorized and an opaque signed `cursor`. Returns `{next, previous, results}`, up to 25 rows. Pass `next` as `cursor` on the same route with identical filters. Unknown and duplicate filters are invalid. Auth errors use the localized error envelope. Throttles return `429` with `Retry-After`.

## Support case investigation

Routes below use `/api/v1/support/tickets/{ticket_id}/investigation/`.

| Suffix | Contract |
| --- | --- |
| `GET customer/` | The submitter's approved account, contact, location and wallet projections. |
| `GET customer/records/{resource}/` | `bookings`, `booking-events`, `payments`, `reconciliation`, `wallet`, `compensation`, or `tickets`. |
| `GET tenant-candidates/` | Related tenant candidates, a minimal name-prefix search, or an exact UUID lookup. |
| `POST tenant-context/` | Strict JSON `{tenant_id,purpose}`. Returns a signed context and expiry. Send the context in `X-Investigation-Context`. |
| `GET tenant/` | The selected business, owner, location and current Wallet and payout status. |
| `GET tenant/records/{resource}/` | `bookings`, `booking-events`, `payments`, `reconciliation`, `wallet`, `compensation`, `members`, `services`, or `scheduling`. Scheduling requires `staff_id`. |

A GET accepts an approved purpose where applicable. Use `PAYMENT_REVIEW`, `BOOKING_REVIEW`, `ACCOUNT_REVIEW`, `BUSINESS_COMPLAINT`, or `TECHNICAL_REVIEW`. The user and tenant scope are derived server-side before filtering. The context is session-bound and is never placed in an application URL. Successful reads have no persistent activity trail. Financial or business mutations are outside this API.

## Support performance

| Reader | Summary | History |
| --- | --- | --- |
| Site owner | `GET /api/v1/owner/support/performance/` | `GET /api/v1/owner/support/history/` |
| Support member | `GET /api/v1/support/performance/me/` | `GET /api/v1/support/performance/me/history/` |

The owner can filter by `support_member_id`. Both surfaces support period, `category`, effective `status`, and exact `ticket_id`. History additionally accepts `date_basis=reply|opened|first_response|closed`. Append `{ticket_id}/conversation/` to a history route to obtain the original description, opening time, category title, first/latest support response, retained deadline and effective closure details together with a page of actual messages. The owner sees actual reply and manual closure actors. The member's performance view shows their own authored replies and the corresponding customer replies. Use the normal case queue for a case conversation. Summary reply and first-response counts use message time; human closure counts use recorded event time. An automatic closure contributes no human closure credit.

History rows return the effective `status`, `closed_at`, and `closure_reason`. At deadline equality, a ticket can remain stored as `IN_REVIEW` while the `CLOSED` filter and projection agree on effective closure. `INACTIVITY` uses the support deadline as `closed_at`, even after maintenance records the event. `MANUAL` uses the human closure event time. Open rows return null closure fields. Each response uses one PostgreSQL evaluation timestamp and reads create no lifecycle events.

Backoffice binds investigation contexts to the current assignment revision.
Sensitive attachment and investigation access ends at effective closure.
Owner Backoffice performance uses independent owner authentication. See the
[Backoffice API](backoffice.md).
