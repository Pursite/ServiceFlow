# Scheduling API

Every endpoint uses a full public Django session. Unsafe methods require CSRF. Responses use `Cache-Control: no-store` and stable localized errors. Local Gregorian dates use `YYYY-MM-DD` in `Asia/Tehran`. Limits and interval precedence are documented in the [Scheduling architecture](../architecture/scheduling.md).

## Provider settings

Routes are relative to `/api/v1/tenants/{tenant_id}/scheduling/me/`. An active member in an editable workspace can manage their own calendar even while provider eligibility is disabled. Membership is resolved from the session and the tenant ID.

| Method and path | Request and response |
| --- | --- |
| `GET policy/` | Policy plus `timezone` and string `revision`. A new provider has virtual defaults at revision `"0"`. |
| `PUT policy/` | Replace `mode`, `minimum_notice_minutes`, `slot_increment_minutes`, `appointment_gap_minutes`, and mode-specific values. Rolling requires `rolling_days`. Fixed requires `fixed_start_date` and inclusive `fixed_end_date`. Inactive values may be omitted or null, and are null on read. Returns the complete policy. |
| `GET weekly/` | Sorted `intervals` and `revision`. |
| `PUT weekly/` | Replace the whole week with `{"intervals":[{"weekday":5,"kind":"WORK","start":"09:00","end":"24:00"}]}`. `kind` also accepts `BREAK`. Omitted weekdays are closed. Returns canonical intervals and `revision`. |
| `GET overrides/?from=…&to=…` | `overrides` with dated interval arrays and `revision`. The date range is half-open and contains up to 31 dates. |
| `PUT overrides/{date}/` | Replace positive working intervals for a date with `{"intervals":[{"start":"09:00","end":"12:00"}]}`. An empty array restores the weekly rules. Returns `date`, `intervals`, and `revision`. |
| `GET blocks/?from=…&to=…` | `blocks` and `revision` for active or upcoming blocks overlapping up to 31 dates. |
| `PUT blocks/{key}/` | Provider-scoped UUID key. Send `starts_at` and `ends_at` as explicit offset-bearing RFC 3339 minute timestamps. `201` creates and `200` updates, returning the key, UTC instants, and `revision`. |
| `DELETE blocks/{key}/` | Remove the block or repeat removal of an absent key. Returns `204` with the current ETag. |

Every management response carries the aggregate ETag. Every write requires that quoted value in `If-Match`. Missing revisions return `428 revision_required` and stale writes return `412 stale_revision`. Refresh and deliberately reapply after a conflict. An identical state replacement leaves the revision unchanged. Updates against an elapsed block return `409 schedule_block_elapsed`. Known storage overlap returns `409 schedule_interval_conflict`; malformed intervals, invalid booking settings, and limits return `400 validation_error` with field codes. A protected appointment capacity conflict returns `409 schedule_has_active_bookings`. An unwired or unavailable authoritative Booking check returns `503 schedule_booking_check_unavailable`. Out-of-scope resources return `404 not_found`.

## Customer availability

`POST /api/v1/tenants/{tenant_id}/providers/{provider_id}/availability/` calculates advisory starts without changing state. Keep selected offering IDs out of URL access logs. The caller needs a full session and no tenant membership. The tenant and provider must qualify for the public Catalog projection.

```json
{
  "from": "2031-12-01",
  "to": "2031-12-02",
  "offerings": [
    {"id": "5f0d7b00-1e1d-40c1-b2e1-9af0b822bee1", "configuration_revision": "1"}
  ]
}
```

Submit one to five distinct offerings in service order. Dates are half-open, up to seven days, with appointment dates through 90 days ahead. Each offering must still be active and compatible for that provider. A changed revision returns `409 offering_terms_changed`. Missing or inaccessible tenant, provider, or offering returns `404 not_found`.

```json
{
  "timezone": "Asia/Tehran",
  "evaluated_at": "2031-12-01T04:00:00Z",
  "hold_creation_enabled": false,
  "customer_duration_minutes": 30,
  "starts_at": ["2031-12-01T05:30:00Z"]
}
```

An empty `starts_at` array means no matching starts. The response omits private hours, block reasons, and appointments. Rate exhaustion returns `429 rate_limited` and `Retry-After`. Redis Security unavailability returns `503 security_unavailable`. Repeated edits during a fenced read return `503 schedule_read_unavailable`. The OpenAPI route `/api/v1/schema/` describes request and response types.

Authenticated availability filters global provider and customer occupancy.
The preview capability indicates whether the workspace can submit a hold request.
The [Bookings API](bookings.md) revalidates the selected start transactionally.
