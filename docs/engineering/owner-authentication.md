# Owner Backoffice authentication

Django Admin and Backoffice use the same configured Account and its existing
username and password. The Account must be an active, non-retired staff
superuser with a usable password. Consult the
[site-owner setup instructions](support-authorization.md#configure-the-site-owner)
to look up an existing Account ID. If an eligible Account does not exist,
`python backend/manage.py createsuperuser` prints its persisted ID.

## Local activation

1. Configure the existing Security Redis service, including
   `ACCOUNTS_REDIS_SECURITY_ENABLED=true` and `REDIS_SECURITY_URL`.
2. Set `SITE_OWNER_USER_ID` to the actual persisted ID. Set
   `BACKOFFICE_OWNER_ENABLED=true` for the local workspace. Leave
   `PLATFORM_SUPPORT_ENABLED=false` unless separately configuring support.
3. Restart Django and open `/backoffice/owner/sign-in/`. Use the same username
   and password as Django Admin.

The fixed fifteen-minute owner Backoffice session is a separate, versioned
Django database session. Its scoped cookie is host-only, HttpOnly, SameSite
Strict and Secure in production. CSRF is enforced on unsafe requests.
Polling does not renew access. The session checks current owner eligibility,
Account security version and password authentication hash. Earlier
factor-bound Backoffice sessions expire under the new contract. Admin,
customer and support sessions have their own authentication boundaries.
Support still uses its Accounts session, password, email OTP and active grant.

## Sensitive operations

Tenant moderation, identity and payout review, grant changes and reassignment
check the current password after the applicable domain Account locks. Exact
replays require current owner authorization and reuse the recorded result.
Passwords are excluded from replay fingerprints and responses.

Password-only privileged access offers less protection against stolen
credentials than the previous TOTP policy. Reconsider stronger privileged
access, ingress and monitoring during Production Security and Release.
See [ADR 0027](../adr/0027-owner-backoffice-credentials.md).
