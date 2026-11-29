# Locations API

All routes below use the `/api/v1/locations/` prefix and appear in the OpenAPI
document at `/api/v1/schema/`. Catalog routes can be called without a session.
`/me/` requires a full public customer session. A customer with an incomplete
identity profile can use the endpoint. Preference responses use `Cache-Control: no-store`.

| Method and path | Input | Successful response |
| --- | --- | --- |
| `GET /countries/` | Optional `search` and `lang` | `200` array of active countries with `code`, `name`, `display_name`, and `coverage` |
| `GET /regions/?country=DE` | Required country code, optional `search` and `lang` | `200` array with `id`, nullable subdivision `code`, `name`, and `country` |
| `GET /cities/?country=IR&region_id=123&search=teh&page=1` | Optional country, region, search, language, and positive page number | `200` with `count`, `next`, `previous`, and `results`, at 25 cities per page |
| `GET /cities/{id}/` | City UUID | `200` city with the same fields as a list item |
| `GET /me/` | Session cookie | `200` preference representation |
| `PUT /me/` | Session cookie, CSRF token, and JSON with `city_id` and optional `country` | `200` saved preference. Repeating an available selection preserves `updated_at`. |
| `DELETE /me/` | Session cookie and CSRF token. Send an empty body. | `204` even when the preference was already unset |

Country codes are two ASCII letters and are normalized to uppercase. City
search is case-insensitive and accepts at most 100 characters. Cities are
ordered by lowercased name, country code, region ID, and city UUID. City and
region responses include parent metadata to distinguish places with the same
name. Catalog queries exclude inactive locations and their descendants. A
well-formed country filter with no matching active country returns an empty list.

Select a country, fetch its regions, and send the returned local `id` as
`region_id` with that country in the city query. If a country has no regions,
query cities by country alone. A known active region from another country
returns `400 validation_error` with `region_country_mismatch` on `region_id`.
A city without a verified region has `region: null`. Region `code` is an
independently verified ISO subdivision code when available.

Use optional `lang=en` or `lang=fa` on catalog reads, preference reads, and
preference PUT responses. `display_name` falls back to canonical `name`.
Search matches canonical, English, and Persian names regardless of `lang`.
Country coverage is `not_imported`, `imported`, or `limited`, based on the
last source publication. See the [coverage and import notes](../engineering/geonames-import.md#coverage-and-ci).

The unset preference has a consistent shape.

```json
{"city": null, "updated_at": null, "is_available": false}
```

Example body for `PUT /api/v1/locations/me/` with the demonstration seed loaded.

```json
{"city_id": "49feec88-9a21-503e-91dc-0de8a0b9c6de", "country": "DE"}
```

Example response.

```json
{
  "city": {
    "id": "49feec88-9a21-503e-91dc-0de8a0b9c6de",
    "name": "Berlin",
    "display_name": "Berlin",
    "timezone": "Europe/Berlin",
    "region": {"id": 1, "code": "DE-BE", "name": "Berlin", "display_name": "Berlin"},
    "country": {"code": "DE", "name": "Germany", "display_name": "Germany", "coverage": "not_imported"}
  },
  "updated_at": "2026-11-26T10:30:00Z",
  "is_available": true
}
```

The session identifies the customer. `user_id` and other extra write fields
are rejected. If a saved city, its region, or its country is deactivated,
`GET /me/` retains the saved city and timestamp and returns `is_available: false`.
The customer can select an available city or clear the saved preference.

Errors use the same JSON envelope as Accounts. A malformed input returns `400
validation_error`. An unknown or unavailable selection has field code
`invalid_location` on `city_id`. A supplied country that disagrees with the
selected city has `country_mismatch` on `country`. A missing or inactive city
detail and an out-of-range page return `404 not_found`. Anonymous, restricted,
and CSRF-failed requests to protected operations return `403` with
`authentication_required`, `forbidden`, or `csrf_failed`. A changed account
snapshot returns `409 session_changed`. A database failure returns `503
location_unavailable`.

```json
{
  "error": {
    "code": "validation_error",
    "message": "Check the submitted fields.",
    "fields": {"country": [{"code": "country_mismatch", "message": "Check this field."}]}
  }
}
```

## Future browser signup

1. Load countries, then regions and cities filtered by the selected parents.
   If a country has no regions, load cities by country. Keep the selected
   City UUID and country in transient frontend state. Offer **Skip for now**.
2. Complete the existing [email or phone signup and verification](accounts.md).
3. Once the browser has a full public session, fetch a fresh masked token from
   `/api/v1/account/auth/csrf/` with `credentials: "include"`. Send the optional location
   `PUT` with credentials, `Content-Type: application/json`, and `X-CSRFToken`.
4. Continue into the future application area even if the preference is unset.
   If saving fails, keep the authenticated session and offer to retry or select
   a city later. For an unavailable city, refresh catalog choices first.

The browser holds the optional selection outside the signup and OTP payloads.
Changing or clearing a preference leaves the identity profile, security
version, and full session assurance intact.

## Language

Send `Accept-Language: fa` or `Accept-Language: en` for human-readable API
messages. Responses preserve codes, field paths, HTTP statuses, and retry
headers. Where a read accepts `lang`, it selects reference-display labels
independently of the error-message language. A bare read has its established
default. See the [language contract](../architecture/internationalization.md#language-selection).
