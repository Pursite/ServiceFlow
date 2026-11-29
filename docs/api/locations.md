# Locations API

The base path is `/api/v1/locations/`. Reference reads are public. Personal preferences require a full Accounts session. Personal responses use `Cache-Control: no-store`. Writes require the existing CSRF token.

| Method and path | Parameters and result |
| --- | --- |
| GET `countries/` | Optional `search`, `lang`. Returns Iran when initialized. |
| GET `regions/` | Optional `country=IR`, `search`, `lang`. Returns selectable Iranian provinces. |
| GET `cities/` | Optional `country=IR`, `region_id`, `search`, `page`, `lang`. Returns up to 25 cities per page with `count`, `next`, `previous`, and `results`. |
| GET `cities/{id}/` | Optional `lang`. Returns a selectable city's UUID, name, localized display name, province, country, and timezone. |
| GET `me/` | Optional `lang`. Returns `city`, `updated_at`, and `is_available`. A retired selection returns a null city with its previous timestamp. |
| PUT `me/` | Requires `city_id`. Optional `country=IR` and matching `region_id`. Returns the saved preference. |
| DELETE `me/` | Requires an empty body. Clears the preference and returns 204. |

Foreign countries, unavailable cities, invalid province IDs, and mismatched province and city combinations are rejected under the existing structured error contract. Language accepts `fa` and `en`.
