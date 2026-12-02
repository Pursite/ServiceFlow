# Authentication delivery and browser deployment

Email/password signup and login work with both delivery channels disabled.
Optional mailbox verification, Forgot Password, and phone ownership operations
require their configured delivery route. Development uses file email and fake
SMS. Tests use locmem email and controlled SMS. Production reads injected
environment variables. Keep all credentials server-side.

## SMTP

Set `EMAIL_ENABLED=true` and select SMTP with `EMAIL_PROVIDER=smtp` or
`EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`. If both are
set, they must agree. Configure the
provider's `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`,
and an authorized `DEFAULT_FROM_EMAIL`. Choose `EMAIL_USE_TLS=true` for
STARTTLS or `EMAIL_USE_SSL=true` for implicit TLS. The other setting must be
false. Configure `EMAIL_TIMEOUT` from 1 to 5 seconds. Ensure the hostname
matches the TLS certificate and the sender meets the provider's authentication
and domain requirements.

## Twilio SMS

Set `SMS_ENABLED=true` and `SMS_PROVIDER=twilio`. Use the provider's
`SMS_TWILIO_ACCOUNT_SID`, API key SID as `SMS_API_KEY`, and API key secret as
`SMS_API_SECRET`. Set `SMS_SENDER_ID` to your approved telephone number or
alphanumeric sender. Set `SMS_TWILIO_ALLOWED_REGIONS` to a comma-separated list
of approved destination regions, such as `US,DE` only if both have been tested
with that sender and use case. Use the verified Twilio default
`SMS_API_BASE_URL=https://api.twilio.com` and set `SMS_TIMEOUT_SECONDS` from
1 to 5 seconds. Twilio receives the ServiceFlow-rendered message.

Twilio keys can carry different permissions. By default, the key SID helps
identify the route. To rotate a key pair under one route, set a stable
`SMS_TWILIO_PRINCIPAL_ID` before that route is first used and verify that the
old and replacement keys represent the same principal, account, and messaging
permissions. Use separate identifiers for separately scoped principals.
[Twilio API keys](https://www.twilio.com/docs/iam/api-keys)

Twilio does not support Iran. Iranian transactional SMS requires a separately
approved route with verified destination coverage, sender registration,
authentication, and template and locale approval. See
[Twilio Iran coverage](https://www.twilio.com/en-us/guidelines/ir/sms).

## Environment reference

| Variables | Purpose and restrictions |
| --- | --- |
| `EMAIL_ENABLED`, `SMS_ENABLED` | Channel switches. Default on in development and tests and off in production. Disable both new and retained routes for the channel. |
| `EMAIL_PROVIDER`, `EMAIL_BACKEND` | Allowlisted email selection. Development uses `file`, tests use `locmem`, and production uses `smtp`. The existing Django backend names remain aliases. |
| `EMAIL_FILE_PATH` | Private file sink in development. Defaults to `.local/mail`. |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | SMTP endpoint, port, authentication, and sender. Inject production credentials through deployment secrets. |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_TIMEOUT` | Select one verified SMTP TLS mode in production. Connection timeout is 1–5 seconds. |
| `SMS_PROVIDER`, `SMS_API_KEY`, `SMS_API_SECRET`, `SMS_SENDER_ID`, `SMS_TWILIO_ACCOUNT_SID` | Fake SMS is limited to development and tests. Twilio account and credential fields apply to the production Twilio adapter. |
| `SMS_TWILIO_PRINCIPAL_ID` | Optional non-secret identifier for a verified Twilio messaging principal. Up to 64 characters, starting with a lowercase ASCII letter and using lowercase letters, digits, periods, underscores, or hyphens. |
| `SMS_API_BASE_URL`, `SMS_TWILIO_ALLOWED_REGIONS`, `SMS_TIMEOUT_SECONDS` | Twilio's fixed HTTPS origin, tested non-Iranian region allowlist, and bounded 1–5 second timeout. |
| `NOTIFICATIONS_RETAINED_PROFILES`, `NOTIFICATIONS_LEGACY_ROUTE_PINS` | Optional JSON list and object. Retain up to four historical profiles per channel. A pin maps a verified bare historical family to its exact same-family configured token. |
| `NOTIFICATIONS_DISPATCH_ENABLED`, `ACCOUNTS_PHONE_RECOVERY_ENABLED` | Independent dispatch and Accounts phone-recovery gates. An enabled recovery option also requires a configured route supporting the Iranian market and requested language. |

For a retained profile, set `provider` to an allowlisted family and use a
`settings` object. Twilio accepts `api_key`, `api_secret`, `sender_id`,
`twilio_account_sid`, `twilio_principal_id`, `twilio_allowed_regions` (array of strings),
`api_base_url`, and `timeout`. Email accepts `file_path`, `host`, `port`,
`username`, `password`, `use_tls`, `use_ssl`, `timeout`, and
`from_address`. The fake SMS profile accepts an empty settings object.
The same validation and environment restrictions apply to defaults and
retained profiles. Consult the [provider switching guide](notification-provider-adapters.md).

## Enable and verify

1. Review the migration and verify Redis Security, broker, keyrings, and
   explicit destination coverage.
2. Configure the selected route and set `NOTIFICATIONS_DISPATCH_ENABLED=true`.
   Start the API, `make worker`, and `make dispatcher`. Restart those processes
   together after changing route configuration.
3. Use an authorized staging recipient to check issuance, expiry, verification,
   and the provider's delivery result before opening the feature to users.
   An API `202` receipt acknowledges the request. The worker records actual
   provider acceptance, rejection, or unknown outcome. Unknown submissions to
   these adapters are terminal to avoid duplicate sends.
4. Set `ACCOUNTS_PHONE_RECOVERY_ENABLED=true` when the SMS route has been
   verified. This switch is independent of the frontend Phone Login and
   Signup flag. The options endpoint reports configuration rather than live
   provider health.

Keep Django Admin at `http://localhost:8001/admin/` and the Vite SPA at
`http://127.0.0.1:5173` in development. For production, use separate HTTPS
hosts and mount Admin only on its own host. Serve the public SPA and API
on the same origin. Keep cookie domains unset and trusted origins explicit.
The trusted reverse proxy must remove or overwrite client-supplied forwarded
HTTPS headers before passing the request to Django.

## Delivery language

The browser supplies its selected language for new verification and recovery
flows. Resends retain the locale stored with the original flow. Security
notices use the request locale. Provider-approved SMS templates remain a
per-purpose and per-locale configuration requirement. See the
[language contract](../architecture/internationalization.md#language-selection).

See [Booking operations](booking-operations.md) for the verified-email fallback and appointment notices. Iranian appointment SMS requires its own approved transactional route.
