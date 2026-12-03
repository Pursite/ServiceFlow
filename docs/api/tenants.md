# Tenant API

Routes are under `/api/v1/tenants/` and appear in `/api/v1/schema/`.
Private operations require the existing full public session. Get a masked
token from `/api/v1/account/auth/csrf/` and send it in `X-CSRFToken` on
mutations. Responses use `Cache-Control: no-store`. UUIDs in paths are scoped
to the authorized tenant. Unavailable scopes and nested IDs return 404.
The public endpoints accept anonymous requests.

`{t}` is a tenant UUID, `{m}` is a membership UUID, `{i}` is an invitation
UUID, and `{img}` is an image UUID. Send quoted `If-Match` revisions from
the latest revisioned response on actions marked **revision**. Stale
revisions get 412, and a missing required revision gets 428. Actions
marked **key** require a UUID `Idempotency-Key`. Use the same key for retries
of the same input. A changed input returns `idempotency_conflict`.
Paged results use an opaque `cursor`, 25 items, and `results`, `next`, and
`previous`. JSON is limited to 32 KiB. Multipart requests permit six MiB.

| Method and path | Inputs and successful response |
| --- | --- |
| GET `me/workspaces/` | Cursor. Accessible workspace summaries. |
| POST `drafts/` | Empty object, key. Tenant detail with owner membership and revision. |
| GET `{t}/` and `{t}/onboarding/` | Workspace detail or missing fields, completion and submission status. |
| PATCH `{t}/profile/` | Revision. Name, category slug, description, Iranian mobile or fixed-line contact phone, optional email, website and social links. Returns workspace. |
| PUT `{t}/mode/` | Revision, `mode` of `SOLO` or `TEAM`. Returns workspace. |
| GET, PUT `{t}/location/` | PUT requires revision, `region_id`, `city_id`, `address`, `postal_code`, and boolean `has_building_number`. Optional `country_code=IR`, `floor`, `unit`, and `address_detail`. Require `building_number` when the choice is true. |
| GET, PUT `{t}/legal-details/` | Owner only. PUT requires revision and `legal_type` (`NATURAL_PERSON` or `LEGAL_ENTITY`). Optional `license_number`. Require an eleven-digit `legal_entity_id` for legal entities. |
| GET `{t}/settings/` | Fixed operational timezone (`Asia/Tehran`) when an address exists. |
| POST `{t}/registration/complete/`, `{t}/moderation/submit/`, `{t}/archive/` | Empty object, revision. Updated workspace. |
| GET `{t}/members/`, `{t}/members/{m}/` | Member list (cursor, role, status) or member record. |
| PATCH `{t}/members/{m}/professional-profile/` | Display name and biography. Returns member record. |
| PUT `{t}/members/{m}/professions/` | `profession_slugs` array. Returns member record. |
| PUT `{t}/members/{m}/role/` | `MANAGER` or `EMPLOYEE`. Returns member record. |
| PUT `{t}/members/{m}/provider-eligibility/` | Boolean `enabled`. Returns member record. |
| POST `{t}/members/{m}/deactivate/`, `{t}/members/me/leave/` | Empty object. Member record or 204 on departure. |
| GET, POST `{t}/invitations/` | GET cursor, role and status. POST key and `items` array of 1–20 objects with Iranian mobile `phone`, `role`, and optional `locale`. Returns redacted managed invitations. |
| POST `{t}/invitations/{i}/revoke/`, `{t}/invitations/{i}/resend/` | Empty object, key for resend. Returns current managed invitation. |
| GET `me/invitations/` | Cursor. Personal invitations for the currently verified phone. |
| POST `me/invitations/{i}/accept/`, `me/invitations/{i}/decline/` | Empty object. Accepted membership or 204. |
| GET, POST `{t}/images/` | Gallery or uploaded image. POST multipart `image`, revision and key. |
| PUT, DELETE `{t}/images/{img}/` | Revision. PUT multipart `image` and key. Updated image or 204. |
| PUT `{t}/images/order/`, `{t}/images/cover/` | Revision. Complete ordered `image_ids` or a nullable `image_id`. Returns gallery. |
| GET `{t}/images/{img}/content/` | Authorized processed WebP bytes. |
| GET `{t}/audit/` | Owner-only cursor page of sanitized action records. |
| GET `public/{t}/` | Approved public profile, contacts, geographic and textual address, gallery and cover, and aggregate profession slugs. Optional `lang=en\|fa`. |
| GET `public/{t}/images/{img}/content/` | Approved attached WebP bytes. |

A new draft, uploaded image, or batch creation returns 201. Exact replay
returns 200 for available results. Successful reads and other response
bodies return 200 unless specified. Public values contain no Accounts
information or unpublished media. Managed invitations contain a masked
destination with only the last two digits, timestamps, role, consent state,
and truthful SMS status. `PROVIDER_ACCEPTED` means accepted by the provider,
not receipt on the handset. Personal invitations remain separate from
provider outcomes and require explicit consent. Pending deliveries blocked
by tenant status report the derived `AWAITING_APPROVAL` value to operators.
Recipients see only eligible pending invitations from approved Team businesses.
Both consent routes return scoped `404 not_found` when the tenant is
unapproved. Reapproval exposes still-valid invitations again. Expiration
remains seven days from creation.

Validation errors use the Accounts error envelope. Role denial returns 403.
State conflicts include `registration_incomplete`, `invitation_unavailable`,
`invitation_conflict`, and `provider_disable_required`. A Booking
obligation conflict returns 409 with `provider_has_active_bookings` and leaves both
the provider and the bookings unchanged. The current Booking fail-closed
gate returns `provider_booking_check_unavailable` if an installed Booking
domain lacks the integration. Expected external delivery problems do not
fail a persisted invitation. [Authority and lifecycle](../architecture/tenants.md)

## Medical registration

Owners select `medical-dental` with `medical_business_type` and
`medical_specialty_slugs` in the revisioned profile PATCH. Workspace and
onboarding responses show the saved selections and missing prerequisites.
Medical assignments use the existing owner-only staff professions route.
Customer visibility and invitation eligibility follow the same publication
gate. Medical approval is available only in explicitly configured local
development and isolated tests.

## Public provider service menu

- Anonymous `GET /api/v1/tenants/public/{tenant_id}/providers/` returns provider
  UUID, professional display name, biography, and active professions containing
  a slug and localized display name. Without a professional name, the response
  uses a localized generic label and a short public reference.
- Anonymous `GET /api/v1/tenants/public/{tenant_id}/providers/{provider_id}/services/`
  returns the selected provider's offering IDs, service IDs, localized names
  and descriptions, `price_tomans` as an integer string, `price_unit: "TOMAN"`, duration in minutes and
  string `configuration_revision`. Preparation and recovery are private
  operational metadata.

Both collections accept `lang=en|fa` (default English) and `cursor`. Each
returns up to 25 entries as `{next,previous,results}`. The same eligibility
predicate governs the existing business detail response's `profession_slugs`
field. Unpublished businesses and unavailable providers return a structured
404. An approved business can have an empty list. Invalid parameters return
400. Neither projection contains private Accounts identifiers or contacts.
The menu displays current offerings without promising appointment availability.

[Private service management](catalog.md#tenant-service-catalog)

## Language

Send `Accept-Language: fa` or `Accept-Language: en` for human-readable API
messages. Responses preserve codes, field paths, HTTP statuses, and retry
headers. Where a read accepts `lang`, it selects reference-display labels
independently of the error-message language. A bare read has its established
default. See the [language contract](../architecture/internationalization.md#language-selection).


The coordinate endpoint is removed, and coordinate keys are excluded from both
private and public representations. Legal identifiers are private. Owner
details are available only through the separate
[owner identity API](owner-identity.md). Approved businesses whose address or
owner review no longer qualifies lose public discovery and invitation consent
until eligibility is restored.

A geographic catalog replacement that invalidates an approved or pending-review address moves the tenant to draft, increments its revision, and clears address confirmation. The owner must explicitly reconfirm the address and obtain moderation approval again. Accepted memberships and unresolved invitations remain stored.

### Customer directory

`GET /api/v1/tenants/directory/?lang=fa|en&cursor=…` requires the existing full
public session. The default locale follows the reference language preference.
The response uses the standard 25-item cursor envelope and returns only
`id`, `name`, `category`, `city`, `description`, `cover_url`,
`cover_width`, `cover_height`, and `is_demo`. The endpoint uses the same
publication rules as public business detail and replies with `no-store`.
The cover URL may be null. Actual media requests recheck publication.

## Wallet and payout account

See the [Wallets API](wallets.md) for private owner balance, settlement and
masked payout routes. Public tenant detail remains independent of the financial
restriction on new reservations.
