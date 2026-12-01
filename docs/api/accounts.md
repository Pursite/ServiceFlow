# Accounts API

Accounts paths are under `/api/v1/account/`. The live OpenAPI document is available
at `/api/v1/schema/`. Requests and responses are JSON.
Every Accounts response uses `Cache-Control: no-store`.

## Browser sessions and CSRF

Start with `GET /api/v1/account/auth/csrf/`. Django sets the HttpOnly CSRF cookie
and returns a masked token. Keep that token in memory and send it on each
unsafe request with its cookie. Fetch a new token after login, logout,
password changes, email edits, or contact verification. Use a same-origin frontend
or a same-origin development proxy.

```javascript
const csrf = await fetch("/api/v1/account/auth/csrf/", {
  credentials: "include",
}).then((response) => response.json());

const response = await fetch("/api/v1/account/auth/register/email/", {
  method: "POST",
  credentials: "include",
  headers: {
    "Content-Type": "application/json",
    "X-CSRFToken": csrf.csrf_token,
  },
  body: JSON.stringify({
    email: "person@example.com",
    password: "a-unique-generated-passphrase",
    confirm_password: "a-unique-generated-passphrase",
  }),
});
```

Registration returns `201` with `{"state":"authenticated","profile_complete":false}`
and a rotated session cookie. Confirm the session through
`GET /api/v1/account/auth/session/` before navigating to `/app`.
Email signup and login require a password and no OTP or delivery provider.
A new signup email remains unverified until the user verifies it in Account
Security.

## Routes

Unsafe routes require CSRF, including those with anonymous access. OTPs are
six-digit strings. Initiation accepts an optional `locale` of `en` or `fa`.
Anonymous verification and resend supply the initiating contact and
`flow_id`. Verification adds `challenge_id` and `code`. Resend supplies
the most recent `challenge_id`. Authenticated contact changes supply the
target contact and challenge ID for verification and resend.

In this table, **Email flow** means `email` and `flow_id`,
**phone flow** means `phone_number` and `flow_id`, and **recovery flow**
means `channel`, the matching contact, and `flow_id`. **OTP** means
`challenge_id` and `code`. **Resend** means the latest `challenge_id`.
**Session** and **Profile** refer to the shapes below.

| Method and path | Session required | Request | Success |
| --- | --- | --- | --- |
| GET `/api/v1/account/auth/csrf/` | Any | No body | `200`, masked `csrf_token` |
| GET `/api/v1/account/auth/session/` | Any | No body | `200`, Session |
| POST `/api/v1/account/auth/logout/` | Any | `{}` | `204` |
| POST `/api/v1/account/auth/logout/all/` | Full | `{}` | `204` |
| POST `/api/v1/account/auth/register/email/` | Anonymous | `email`, `password`, `confirm_password` | `201`, Session |
| POST `/api/v1/account/auth/email/verify/` | Anonymous, legacy reservation | Email flow and OTP | `200`, Session |
| POST `/api/v1/account/auth/email/resend/` | Anonymous, legacy reservation | Email flow and resend | `202`, flow receipt |
| POST `/api/v1/account/auth/email/reclaim/start/` | Anonymous, legacy reservation | `email`, optional `locale` | `202`, flow receipt |
| POST `/api/v1/account/auth/email/reclaim/verify/` | Anonymous, legacy reservation | Email flow, OTP, `new_password`, `confirm_password` | `200`, Session |
| POST `/api/v1/account/auth/email/reclaim/resend/` | Anonymous, legacy reservation | Email flow and resend | `202`, flow receipt |
| POST `/api/v1/account/auth/login/email/` | Anonymous | `email`, `password` | `200`, Session |
| POST `/api/v1/account/auth/phone/start/` | Anonymous | `phone_number`, optional `locale` | `202`, flow receipt |
| POST `/api/v1/account/auth/phone/verify/` | Anonymous | Phone flow and OTP | `200`, Session |
| POST `/api/v1/account/auth/phone/resend/` | Anonymous | Phone flow and latest challenge ID | `202`, flow receipt |
| GET `/api/v1/account/me/` | Full | No body | `200`, Profile |
| PATCH `/api/v1/account/me/` | Full | At least one of `first_name`, `last_name` | `200`, Profile |
| POST `/api/v1/account/me/phone/start/` | Full | `phone_number`, `proof`, optional `locale` | `202`, challenge receipt |
| POST `/api/v1/account/me/phone/verify/` | Full | `phone_number` and OTP | `200`, Profile |
| POST `/api/v1/account/me/phone/resend/` | Full | `phone_number` and resend | `202`, challenge receipt |
| POST `/api/v1/account/me/email/change/` | Full | `email`, `current_password` | `200`, Profile |
| POST `/api/v1/account/me/email/ownership/start/` | Full | `current_password`, optional `locale` | `202`, challenge receipt |
| POST `/api/v1/account/me/email/ownership/verify/` | Full | OTP | `200`, Profile |
| POST `/api/v1/account/me/email/ownership/resend/` | Full | Latest challenge ID | `202`, challenge receipt |
| POST `/api/v1/account/me/reauth/password/` | Full | `purpose`, `current_password` | `200`, proof receipt |
| POST `/api/v1/account/me/reauth/phone/start/` | Full | `purpose`, optional `locale` | `202`, challenge receipt |
| POST `/api/v1/account/me/reauth/phone/verify/` | Full | `purpose` and OTP | `200`, proof receipt |
| POST `/api/v1/account/me/reauth/phone/resend/` | Full | `purpose` and resend | `202`, challenge receipt |
| POST `/api/v1/account/me/password/set/` | Full | `proof`, `new_password`, `confirm_password` | `204` |
| POST `/api/v1/account/me/password/change/` | Full | `current_password`, `new_password`, `confirm_password` | `204` |
| GET `/api/v1/account/auth/password/recovery/options/` | Any | No body | `200`, `email_available` and `phone_available` |
| POST `/api/v1/account/auth/password/recovery/start/` | Anonymous | `channel` and matching contact, optional `locale` | `202`, flow receipt |
| POST `/api/v1/account/auth/password/recovery/verify/` | Anonymous | Recovery flow and OTP | `200`, reset proof receipt |
| POST `/api/v1/account/auth/password/recovery/resend/` | Anonymous | Recovery flow and resend | `202`, flow receipt |
| POST `/api/v1/account/auth/password/recovery/complete/` | Anonymous | `channel`, `flow_id`, `proof`, `new_password`, `confirm_password` | `204`, browser stays anonymous |

## Phone OTP login and signup

Phone OTP signs in the eligible owner of a verified phone and supports
phone-first signup. Email sign-in always uses a password.

Start a phone flow with a normalized phone number and optional locale:

```http
POST /api/v1/account/auth/phone/start/
```

```json
{
  "phone_number": "+12025550123",
  "locale": "en"
}
```

The `202` response contains `flow_id`, `challenge_id`, and `expires_in`. It
never contains the OTP or tells the caller whether that phone already has an
account. The OTP is delivered through the configured Notifications channel.
Submit the same phone and flow IDs with the six-digit OTP string:

```http
POST /api/v1/account/auth/phone/verify/
```

```json
{
  "phone_number": "+12025550123",
  "flow_id": "ae490563-9e9e-4951-b9f2-2149965368a4",
  "challenge_id": "68e5aeb1-e888-47f0-8fbe-b134b2407705",
  "code": "012345"
}
```

On successful verification, an existing eligible verified phone owner receives
a rotated authenticated Django session. If there is no owner, the service
creates the phone-first account only within the successful OTP redemption
transaction, marks that phone verified, and establishes its session. The
response is the Session shape shown above. Invalid, expired, superseded, and
replayed codes do not establish a session.

To resend, submit the same phone, `flow_id`, and most recent `challenge_id` to
`POST /api/v1/account/auth/phone/resend/`. The endpoint applies the same rate
limits and cooldown as issuance. Use the challenge ID returned by an accepted
replacement; an older challenge cannot be used to bypass replacement or the
initiating browser-session binding. Resend receipts never contain an OTP.

A challenge receipt has `challenge_id` and `expires_in`. A flow receipt
also has `flow_id`. For anonymous flows, `expires_in` is a 300-second
ceiling shared between real and decoy responses. The reservation, browser
flow, or authorization may expire sooner. A proof receipt has `proof` and
`expires_in`.

Session inspection returns `{"state":"anonymous","profile_complete":null}`
until the browser has full public authentication. A login response can be
`{"state":"authenticated","profile_complete":false}`. Profile responses
include only the current user's fields:

```json
{
  "email": "person@example.com",
  "phone_number": null,
  "first_name": "",
  "last_name": "",
  "has_verified_email": true,
  "has_verified_phone": false,
  "has_usable_password": true,
  "profile_complete": false
}
```

## Workflow rules

- **Email registration:** A normalized email is claimed atomically. A
  duplicate address returns the generic conflict response. Legacy reservations
  can finish verification or use mailbox reclaim until they expire. Reclaim
  creates a fresh verified account without transferring the provisional
  account's data or password. Permanent accounts are outside reclaim.
- **Phone login:** Use an Iranian mobile number in local, `+98`, or `0098` format. New accounts
  are created after verification. An existing trusted phone signs in its
  current eligible owner. A profile is complete once both names and a verified
  phone are present. `profile_complete` reports onboarding status and does
  not change whether an administrator has enabled the account.
- **Resend:** Use the newest challenge ID returned for the same flow, target,
  purpose, and browser session. An activated replacement supersedes the old
  code. A generic resend receipt may queue no replacement. The last delivered
  code remains usable while it is still active in Redis. A consumed or
  exhausted predecessor cannot activate a prepared
  replacement. An anonymous flow can reissue an expired code while its
  authorization remains valid. An expired authenticated challenge requires
  a fresh initiation. Contact changes require another step-up proof.
- **Email edit and optional ownership:** Submit the current password and the
  proposed email to `me/email/change/`. A real change clears verification and
  invalidates earlier sessions, proofs, and challenges. A same-address save
  preserves verification. A passwordless user must Set Password first.
  To opt in to Email Recovery, start ownership verification with the current
  password, then verify the OTP sent to the stored email. Ownership operations
  never accept a destination supplied by the client.
- **Phone changes:** Use an action-bound proof at start. Ownership of the
  proposed phone is confirmed by a separate OTP. Updating the phone advances
  its ownership revision and invalidates older sessions and proofs.
- **Passwords:** New passwords must be 15–128 characters and pass Django
  validators. Public step-up proofs are one-time and bind to the user, purpose,
  session, and account version for five minutes. The supported purposes are
  `change_phone` (password or verified-phone OTP) and `set_password` (verified-phone
  OTP). Ordinary Change Password verifies the current password and requires no OTP.
- **Recovery:** Choose `channel: "email"` with a verified `email`, or
  `channel: "sms"` with a verified `phone_number`. When both are verified, choose
  either. A user with neither verified contact cannot securely self-recover a
  forgotten password. Passwordless accounts sign in by phone and use Set Password.
- **Sessions:** Local logout clears the cookie session presented with the
  request. Logout-all invalidates every older session for the account.
  Serialize login, logout, and credential changes in the browser so competing
  responses cannot replace a newer cookie with a stale one.

## Choosing a password

Clients must send the exact chosen value twice, including any spaces. Email
registration uses `password` and `confirm_password`. Reclaim, Set Password,
Change Password, and recovery completion use `new_password` and
`confirm_password`. Confirmation is write-only and is discarded before the
service receives the request. A missing or mismatched confirmation leaves a
reauthentication or reset proof unspent. Email login and current-password
reauthentication use their existing single credential.

Use `GET /api/v1/account/me/` after login. A React client can display **Set
Password** for `has_usable_password: false` and **Change Password** for
`has_usable_password: true`. Forgot Password is the separate anonymous OTP
flow. Use the CSRF bootstrap and session cookies for each unsafe request.

**Set Password** requires verified-phone reauthentication with purpose
`set_password`. Submit the one-time proof and both values to
`/api/v1/account/me/password/set/`.

```json
{
  "proof": "paste-the-issued-step-up-proof",
  "new_password": "ExampleStrongPassword123!",
  "confirm_password": "ExampleStrongPassword123!"
}
```

**Change Password** requires a usable current password. Submit to
`/api/v1/account/me/password/change/`.

```json
{
  "current_password": "CurrentStrongPassword123!",
  "new_password": "NewStrongPassword456!",
  "confirm_password": "NewStrongPassword456!"
}
```

Both return `204` with an empty body on success. Refresh the CSRF token
after the current session rotates. Reusing the authenticated current password
returns `400 password_reuse`.

**Forgot Password** begins with the selected channel. Options are service-wide
and contain no account information. A `202` receipt can represent a decoy and
does not confirm delivery. Example request to `auth/password/recovery/verify/`:

```json
{
  "channel": "email",
  "email": "person@example.invalid",
  "flow_id": "ff1cceb2-9195-4684-b5ff-61ef7d1b5c54",
  "challenge_id": "1bd4ceab-0c19-4722-bf52-f586b4ad54dc",
  "code": "123456"
}
```

Verification returns `200` with `proof` and `expires_in`. In the same browser,
submit to `auth/password/recovery/complete/`:

```json
{
  "channel": "email",
  "flow_id": "ff1cceb2-9195-4684-b5ff-61ef7d1b5c54",
  "proof": "paste-the-issued-reset-proof",
  "new_password": "NewStrongPassword789!",
  "confirm_password": "NewStrongPassword789!"
}
```

Completion returns `204`, invalidates old sessions, and leaves the browser
anonymous. A verified code or proof cannot be replayed. The React application
returns to Login so the user can establish a new session with the new password.

## Errors

```json
{"error":{"code":"invalid_otp","message":"The code is invalid or expired."}}
```

A mismatch is a field-level validation error:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Check the submitted fields.",
    "fields": {
      "confirm_password": [{"code": "password_mismatch", "message": "Check this field."}]
    }
  }
}
```

- `400` covers input and credential errors, including `parse_error`, `validation_error`,
  `invalid_credentials`, `invalid_otp`, `invalid_flow`, `invalid_challenge`,
  `invalid_proof`, `weak_password`, and `password_reuse`.
- `403` covers `csrf_failed`, `authentication_required`, and `forbidden`.
  Cookie-session authentication uses DRF's 403 convention.
- `409` covers safe conflicts including `identity_conflict`,
  `session_changed`, `password_state_conflict`, `email_verification_unavailable`, and `reauthentication_unavailable`.
- `405 method_not_allowed` covers unsupported methods.
- `413` and `415` cover `request_too_large` and `unsupported_media_type`.
- `429 rate_limited` includes `Retry-After`.
- `503 security_unavailable` means a required security or delivery dependency
  could not confirm the operation. Refresh session state before retrying a
  credential or identity mutation. An OTP consumed before an uncertain
  commit needs a new verification flow.

Use the development file email backend and isolated fake SMS adapters to
exercise delivery. The API never returns OTP values.

Requests are limited to 16 KiB. The API rejects unknown fields, duplicate
JSON keys, and non-object bodies. OTP issue and resend use a 60-second
per-purpose destination cooldown with a shared five-per-hour destination
budget, independent session and address budgets, and five failed attempts
per challenge. Local logout remains available during a Redis Security outage.

Redis checks the HMAC-SHA256 digest, challenge binding and attempt budget and
consumes the code atomically. PostgreSQL preserves rate admissions across
Redis restarts and commits a unique redemption receipt with the account
change or reset-proof issuance. An epoch change invalidates old codes. Notifications persists the
delivery payload encrypted and sends it only for an eligible challenge.
[OTP lifecycle and recovery](../adr/0006-redis-otp-and-notifications.md)

## Language

Send `Accept-Language: fa` or `Accept-Language: en` for human-readable API
messages. Responses preserve codes, field paths, HTTP statuses, and retry
headers. Where a read accepts `lang`, it selects reference-display labels
independently of the error-message language. A bare read has its established
default. See the [language contract](../architecture/internationalization.md#language-selection).
