# Platform support and owner administration

Only the configured active, non-retired staff superuser can use Django Admin, including custom administrative views. An unset or non-matching ID denies Admin access. Another superuser does not inherit site ownership, and a platform support grant provides no Admin access. Domain policies still apply to tenant moderation, payout, identity, and Booking recovery operations.

## Configure the site owner

Use the project's activated Python environment. Open the management shell against the intended database to identify an existing eligible account.

```bash
python backend/manage.py shell
```

```python
from django.contrib.auth import get_user_model

User = get_user_model()
list(
    User.objects.filter(is_active=True, is_staff=True, is_superuser=True, retired_at__isnull=True)
    .order_by("pk")
    .values_list("pk", "username")
)
```

This query is read-only. Match the Account ID to the intended username. If no eligible account exists and you intend to provision one, run `python backend/manage.py createsuperuser`. Django's normal prompts, environment-backed credentials for `--noinput`, validation, and `--database` option still apply. The command displays the ID of the Account it creates.

```text
Superuser created successfully.
User ID: 15

To configure this account as the ServiceFlow site owner,
add the following line to your environment configuration:

SITE_OWNER_USER_ID=15
```

Set the actual persisted ID as an unquoted positive integer. The number in this example is illustrative.

```dotenv
SITE_OWNER_USER_ID=15
PLATFORM_SUPPORT_ENABLED=false
```

Restart Django after updating the environment. The command writes neither owner configuration nor support grants. Missing owner configuration closes Admin, and malformed values cause Django to reject the configuration at startup.

## Provision and use support access

Set grants from the owner-only Accounts Admin page at `/admin/accounts/platformsupportgrant/authorize/`. Supply the target Account ID and the owner's current password. A target must have a usable password and a permanent verified email and must remain eligible for a full public Accounts session. Grant, disable, revoke and restore are durable changes. Each change increments the grant revision and adds an immutable grant event. Existing staff flags and tenant memberships confer no support capabilities.

Keep `PLATFORM_SUPPORT_ENABLED=false` until the deployment has verified Security Redis and guarded email delivery. Invoke `POST /api/v1/support/session/start/` with the user's current password from a full authenticated session and include CSRF. Submit the five-minute code and challenge ID to `POST /api/v1/support/session/verify/`. Accounts commits a one-time redemption receipt and a scoped 15-minute server session. The scoped HttpOnly cookie is SameSite Strict and Secure in production. The originating session, account security version and grant revision must remain current. `GET /api/v1/support/session/` returns the expiration and `POST /api/v1/support/session/logout/` ends elevation. Public logout or account security changes invalidate the bound support session.

The owner manages access and reviews historical performance. Support may review, reply, extend a deadline and close a ticket through the support API. It can view its own response history and inspect case-scoped business and financial records. Backoffice uses the documented auth and domain endpoints. Existing private media ACLs and the accounting trust boundary remain enforced. No host configuration or production activation ships with this phase.

Successful resource views create no per-read records. This minimizes surveillance and duplicate personal-data retention. It also means operators cannot reconstruct every successful historical disclosure. Retained evidence includes grant decisions, Account authentication and security audit, actual authored replies, and lifecycle events. Use the existing approved security logging for denied authentication, access violations and abuse. Case context uses a short-lived signed token bound to the current account, grant revision, support session, Ticket, purpose and selected tenant. Store it only in the active client context and send it as a header. Redact that header, cookies, passwords, codes, case content, and financial payloads from telemetry. Retention and erasure policies require separate decisions.

See [report and investigation routes](../api/reports.md), [Tickets](../api/tickets.md), and [Accounts architecture](../architecture/accounts.md).

## Backoffice assignment scope

Use the Backoffice support workspace for daily operations. The active support
grant and its current assignment revision govern queue, mutations, private
media and investigation. At effective closure, the assignee retains conversation
read access. See [Backoffice operations](backoffice-operations.md).
