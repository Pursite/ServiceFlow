# Catalog API

The read-only routes below are published at `/api/v1/schema/`. Clients can
call them anonymously, without a session or CSRF token. Responses are JSON
and carry `Cache-Control: no-store`.

| Method and path | Optional query parameters | `200` response |
| --- | --- | --- |
| `GET /api/v1/catalog/business-categories/` | `lang`, `search` | Active category items |
| `GET /api/v1/catalog/professions/` | `lang`, `search`, `business_category` | Active profession items |
| `GET /api/v1/catalog/service-templates/` | `lang`, `search`, `business_category`, `profession` | Active template items including `suggested_duration_minutes` |

All three routes return unpaginated arrays ordered by configured sort order,
case-insensitive English name, and slug. Each item has `slug`, the canonical
English `name`, `display_name`, and `display_description`. A template returns
its suggested duration as a positive integer or `null`. The duration is an
editable suggestion. An independently configured tenant service will own its
actual duration and price.

Use `lang=en` or `lang=fa`. English is the default. Persian names and
descriptions each fall back independently to English when absent. An absent
description is `""`. `search` matches substrings in either language regardless
of `lang`. It is case-insensitive, trimmed and NFC-normalized, with a limit of
100 characters after normalization. Blank search returns the unsearched list.
Different Persian code points that NFC leaves distinct are matched literally.

Filter values are canonical lowercase ASCII slugs of up to 80 characters.
Well-formed unknown or inactive filters return `200 []`. Both template filters
apply to the same template, and each linked category and profession must be
active. A category–profession link is independent of this intersection.
Without filters the list includes each active entry, including one with no
active links. The links are suggestions and grant no eligibility.

```text
GET /api/v1/catalog/business-categories/?lang=fa
GET /api/v1/catalog/professions/?business_category=mens-barbershop&lang=en
GET /api/v1/catalog/service-templates/?business_category=mens-barbershop&lang=fa
GET /api/v1/catalog/service-templates/?profession=barber
GET /api/v1/catalog/service-templates/?business_category=mens-barbershop&profession=barber
GET /api/v1/catalog/service-templates/?search=haircut
```

```json
[
  {
    "slug": "mens-haircut",
    "name": "Men's Haircut",
    "display_name": "Men's Haircut",
    "display_description": "",
    "suggested_duration_minutes": 30
  }
]
```

Duplicate parameters, unknown parameters, invalid syntax, invalid language,
and excessive length return `400 validation_error`. Field codes are
`duplicate_parameter`, `unknown_field`, `invalid`, `invalid_choice`, and
`max_length`. Unknown parameters use `non_field_errors`. `HEAD` and `OPTIONS`
are supported. Write methods return `405 method_not_allowed`. An unsupported
`Accept` header returns `406 not_acceptable`. Database failures return
`503 catalog_unavailable` with a generic message.

```json
{
  "error": {
    "code": "validation_error",
    "message": "Check the submitted fields.",
    "fields": {"profession": [{"code": "invalid", "message": "Check this field."}]}
  }
}
```

## Tenant service catalog

The management prefix is `/api/v1/tenants/{tenant_id}/catalog/`. All
identifiers in these routes are UUIDs except template slugs and currency
codes. Use an eligible full Accounts session, JSON for writes, and
`X-CSRFToken` for unsafe methods. Bodies and query strings reject unknown
and duplicate fields. Responses follow the existing structured
`{"error":{"code":"…","message":"…","fields":{}}}` envelope.

| Method and relative route | Payload or query | Result |
| --- | --- | --- |
| GET `currency/` | None | Currency code and exponent or null, lock state, tenant revision, and owner-only currency choices in `supported_currencies`. |
| PUT `currency/` | `{"code":"EUR"}` and tenant `If-Match` | Owner configuration with updated tenant ETag. |
| GET `me/templates/` | `scope=recommended\|all`, `search`, `lang=en\|fa`, `page` | Active templates with match flags and an existing offering ID or null. |
| GET `me/offerings/` | `cursor`, `is_active=true\|false` | Personal offerings. |
| POST `me/offerings/from-template/` | Creation terms, `template_slug`, optional personal override fields, and UUID `Idempotency-Key` | New offering, 201, or existing offering, 200. |
| POST `me/offerings/custom/` | Creation terms, required `name`, optional `name_fa`, `description`, `description_fa`, and UUID `Idempotency-Key` | New offering, 201, or existing offering, 200. |
| GET `me/offerings/{offering_id}/` | None | Personal offering with an offering ETag. |
| PATCH `me/offerings/{offering_id}/` | Nonempty price, duration, buffers, or text fields and offering `If-Match` | Updated personal offering with ETag. |
| PUT `me/offerings/{offering_id}/activation/` | `{"is_active":true}` or false and offering `If-Match` | Updated personal offering with ETag. |
| GET `providers/offerings/` | `provider_id`, `is_active`, `cursor` | Owner's tenant or manager's own and employee offerings. |
| PATCH `providers/{provider_id}/offerings/{offering_id}/commercial-terms/` | Nonempty subset of `price_amount` and `duration_minutes`, and offering `If-Match` | Owner override of another eligible active member in this tenant. Overall provider eligibility is independent. |

Creation requires currency, price and duration. For example
`{"template_slug":"mens-haircut","currency":"EUR","price_amount":"20.00","duration_minutes":30,"buffer_after_minutes":5,"is_active":true}`.
Amounts are decimal strings with currency-specific precision. Zero prices
are valid. Duration is 1–720 minutes. Both buffers default to zero and take
whole values from 0–180. Activation defaults to false. Template creation
overrides are `name_override`, `name_fa_override`, `description_override`,
and `description_fa_override`. PATCH uses the four unsuffixed field names.
Null inherits on templates. Blank Persian names fall back to English.
Blank description overrides clear that language. Custom offerings edit
their own definition, so their primary name cannot be blank or null.

The private offering carries `id`, `service_id`, `provider_id`,
`provider_display_name`, `provider_membership_status`, `definition_kind`,
`template_slug`, `base_text`, `overrides`, effective
`name` and `description`, `price_amount`, `currency`, `currency_minor_units`,
`duration_minutes`, both buffers, `is_active`, `revision`,
`configuration_revision`, `created_at`, and `updated_at`.
Offering revisions are decimal strings. Use them quoted in `If-Match`.
Listings use 25 results and `next`, `previous`, `results`. Template lists
also include `count`.

Decimal-string spelling is part of the normalized request fingerprint.
An identical authorized creation retry returns the current offering even
after edits or retirement of the global template. A different request for the
same key returns `409 idempotency_conflict`. Other conflicts are
`offering_exists`, `template_unavailable`, `service_currency_required`,
`currency_changed`, `currency_locked`, and `invalid_transition`.
Missing `If-Match` returns `428 revision_required`. Stale ETags return
`412 stale_revision`. Invalid input returns `400 validation_error`.
Out-of-scope objects return `404 not_found`. Authentication, CSRF and role
failures follow the common 403 responses. Database failures return
`503 tenant_unavailable`. API responses use `Cache-Control: no-store`.

For provider-first public routes see [Tenant API](tenants.md#public-provider-service-menu).

## Language

Send `Accept-Language: fa` or `Accept-Language: en` for human-readable API
messages. Responses preserve codes, field paths, HTTP statuses, and retry
headers. Where a read accepts `lang`, it selects reference-display labels
independently of the error-message language. A bare read has its established
default. See the [language contract](../architecture/internationalization.md#language-selection).
