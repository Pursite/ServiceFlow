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
