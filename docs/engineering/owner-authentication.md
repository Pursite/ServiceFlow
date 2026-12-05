# Owner Backoffice authentication

Owner Backoffice authorization uses the configured Account's username,
password and authenticator code. It is independent of ordinary Accounts,
platform support and Django Admin authentication. The fixed fifteen-minute
owner session uses Django's database-backed session store without normal
Django login keys. The owner cookie is host-only, HttpOnly, SameSite Strict,
Secure in production, and scoped to `/api/v1/backoffice/owner/`. Unsafe
requests require CSRF. Polling does not renew access.

## Enrollment and activation

1. Obtain authorized operator access and a private interactive terminal free
   of recording or shared screen capture. Verify the target database and role.
2. Select the intended active, non-retired staff superuser using the existing
   [site-owner setup instructions](support-authorization.md#configure-the-site-owner).
   Set its persisted ID as `SITE_OWNER_USER_ID`.
3. Configure Security Redis and a dedicated `BACKOFFICE_TOTP_KEYS` JSON keyring
   containing Base64 encodings of randomly generated 32-byte encryption keys.
   Set `BACKOFFICE_TOTP_ACTIVE_KEY_ID` to an entry. Keep
   `BACKOFFICE_OWNER_ENABLED=false` during enrollment. Store the key outside
   source control. The key must differ from other ServiceFlow security keys.
4. Run `python backend/manage.py manage_owner_authenticator enroll`.
   Confirm the reported database and Account ID, then supply the existing
   password. Set up a time-based entry in a trusted authenticator using the
   seed shown once on the private terminal. Use six digits, 30 seconds, and
   the standard SHA-1 TOTP profile. Enter the new code to confirm enrollment.
   Save an encrypted offline authenticator backup under owner control.
5. After reviewing HTTPS, cookies, Redis, clock synchronization, and recovery,
   explicitly configure `BACKOFFICE_OWNER_ENABLED=true` and restart Django.
   Open `/backoffice/owner/sign-in/`. Enrollment verifies and consumes a code.
   Wait for the next code before logging in.

Neither the configured owner nor their credentials are provisioned by
migrations. Missing configuration, earlier revision sessions, failed factor
decryption and unavailable Security Redis fail closed.

## Fresh authentication and recovery

Administrative grant changes, tenant moderation, identity and payout review,
and manual ticket reassignment need the password and a new code. Accounts
locks the factor row and compares the matched time step to its persisted
highest accepted step. Successful commands commit the step, domain mutation,
and safe replay result together. Rejected domain operations roll back the
fresh step. An exact completed command replay still requires a current valid
owner session and returns the recorded result without authenticating a new
step or invoking the domain again. Password and TOTP are excluded from replay
fingerprints.

Use the encrypted authenticator backup if the device is unavailable. An
authorized operator with the password can run
`python backend/manage.py manage_owner_authenticator replace` and verify a
new factor. Replacement increments the generation and invalidates earlier
sessions. With neither password nor authenticator, recover the configured
Account through the separately controlled deployment procedure before factor
enrollment. The web application offers no password-only recovery.

For key rotation, retain the previous key, set a new active key, and run
`python backend/manage.py manage_owner_authenticator rotate-key` in the
verified private terminal. Confirm authentication and backup recovery before
retiring the old key. Re-encryption preserves factor generation and the
highest accepted time step. A restored database may contain old factor state
and sessions. Keep owner Backoffice disabled until authorized operator review
and factor replacement are complete. Preserve credentials and key backups
according to the deployment retention policy.

Django Admin keeps its established owner-only authentication. Backoffice
TOTP does not add TOTP to Admin. Review Admin authentication and production
ingress isolation separately before deploying privileged workflows.
