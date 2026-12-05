# Backoffice API

All endpoints return private no-store responses. Unsafe methods require CSRF.
Credentials and SHEBA evidence are write-only. UUID replay keys bind exact
command terms, excluding authentication secrets. `If-Match` carries a quoted
revision. Invalid or out-of-scope resources yield a uniform 404.

## Sessions and support scope

The owner root is `/api/v1/backoffice/owner/`. Use `POST session/login/` with
`{username,password,code}`, `GET session/` for role, Account, expiration and
capabilities, and `POST session/logout/` for cookie-scoped logout. Bootstrap
CSRF through the existing Accounts endpoint. Support uses the existing
`/api/v1/support/session/` family.

`GET /api/v1/support/workspace/` projects assigned active, unanswered,
follow-up, due soon, recently closed and unread counts. The existing
`/api/v1/support/tickets/` family is scoped to the current assignment. Owner
workspace equivalents live at `tickets/` under the owner root. Use the existing
[Tickets API bodies](tickets.md) and add a quoted `If-Assignment-Match` to
support mutations. Queue filters include `category,status,ticket_id,from,to,
activity_from,activity_to,awaiting_reply,due_soon`. Owner filters also support
`assignee_id` and `assignment_state`. Date ranges use inclusive start and
exclusive end in Tehran local dates.

Use `GET /api/v1/tickets/me/unread/` or `GET /api/v1/support/tickets/unread/`
for the scoped count. Ticket detail and message pages expose a short-lived
acknowledgment snapshot. POST `{snapshot}` to the ticket's `acknowledge/`
endpoint. The current acknowledgment position never moves backwards.
Closed assigned conversations remain available to support, while their
attachments and investigation become unavailable at the effective deadline.

[Investigation and performance](reports.md) keep their existing routes and
bodies. The structured tenant context is now bound to the current assignment
revision. Put it in `X-Investigation-Context` only. Owner performance also
uses `support/performance/`, `support/history/`, and
`support/history/{ticket_id}/conversation/` under the owner root.

## Owner actions and directories

| Method and suffix | Input |
| --- | --- |
| `GET dashboard/` | Existing report period |
| `GET customers/`, `tenants/`, `bookings/`, `payments/`, `wallets/`, `support-members/` | Resource-specific lookup and filters, bounded cursor |
| `GET {directory}/{id}/` and `GET {directory}/{id}/records/{resource}/` | Resource- and object-scoped projection |
| `POST tenants/{id}/moderation/` | `{decision,reason?,note?,reauth:{password,code}}` |
| `POST tenants/{id}/owner-identity-review/` | `{decision,reason?,reauth}` |
| `POST tenants/{id}/payout-review/` | `{decision,reason?,evidence_sheba?,reauth}` |
| `POST support-members/{id}/grant/` | `{status,reauth}`, revision zero for a new grant |
| `POST support-members/{id}/availability/` | `{accepting_tickets}`, revision zero before preference creation |
| `POST tickets/{id}/assignment/` | `{support_member_id,reauth}` and observed assignment revision |

All fresh-authentication commands require a UUID `Idempotency-Key`. A stale
revision returns 412, a missing required revision 428, and conflicting replay
terms 409. An owner may inspect their assignment workload separately from
historical reply performance. Currency amounts use exact integer TOMAN values
serialized as decimal strings. The [OpenAPI endpoint](../../backend/config/urls.py)
registers the Backoffice routes.
