# Authentication delivery and browser deployment

Email/password signup and login work with both delivery channels disabled.
Optional mailbox verification, Forgot Password, and phone ownership operations
require their configured delivery route. Development uses file email and fake
SMS. Tests use locmem email and controlled SMS. Production reads injected
environment variables. Keep all credentials server-side.

## SMTP

Set `EMAIL_ENABLED=true` and
`EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`. Configure the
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

Twilio does not support Iran. For a launch that requires Iranian destinations,
onboard a regional provider such as Kavenegar through a separate adapter and
review the applicable requirements. The provider's VerifyLookup API can accept
an approved template and a ServiceFlow-generated code. Implement explicit
destination routing and a versioned template map by purpose and locale.
Redact request URLs, recipients, and payloads, and confirm the contract through
staging before enabling that region. Kavenegar credentials cannot activate the
existing Twilio route. [Twilio Iran coverage](https://www.twilio.com/en-us/guidelines/ir/sms) · [Kavenegar VerifyLookup example](https://github.com/kavenegar/kavenegar-examples-python/blob/master/verify_lookup.py)

## Enable and verify

1. Review the migration and verify Redis Security, broker, keyrings, and
   explicit destination coverage.
2. Configure the selected route and set `NOTIFICATIONS_DISPATCH_ENABLED=true`.
   Start the API, `make worker`, and `make dispatcher`. Restart those processes
   after changing configuration.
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
