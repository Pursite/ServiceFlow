# Release candidate preparation

The repository owner, `Pursite`, dispatches or reruns **Prepare release candidate** on `main` for a
version such as `v0.1.0`. Update `pyproject.toml` through a reviewed PR first
when the version changes. The workflow verifies that the dispatched SHA is
current `main`, that the latest matching push CI run passed its required gate,
and that an existing tag of the same version, if present, resolves to the
same commit.

Download the private Actions artifact. It contains a deterministic source
archive, `SHA256SUMS`, a manifest with version, source SHA and CI run
attempt, and draft release notes. Verify with `sha256sum -c SHA256SUMS`.
Review the notes against the actual commit range. The archive includes
source, docs, license and dependency locks. It does not bundle dependencies.
The artifact is retained for 14 days. Checksum and recorded CI identity are
available today. Signed GitHub attestations depend on private repository
entitlement.

Publishing is a separate owner action. Obtain authorization, confirm the
exact verified SHA, create or verify an annotated version tag, and publish
the reviewed files and notes in a GitHub Release. Candidate preparation has
read-only repository permissions and performs no deployment.

## Future staging and production contract

Provision and approve the host, domains, monitoring, provider routes, and
staging and production environments before adding deployment jobs. Use
short-lived OIDC credentials where the target supports them, or equivalent
scoped environment credentials. Require explicit promotion approval, pinned
artifact digest, and an independently verified staging run. Confirm available
environment protections before relying on GitHub to enforce approvals.

Review migrations as a separate release operation. Assess table locks and
compatibility with both app and worker versions. Take a PostgreSQL backup,
verify restore readiness, and approve the exact migration plan separately.
Prefer backward-compatible expand/contract changes and defer destructive
cleanup in mixed-version deployments.

Roll the app, worker and dispatcher using the reviewed playbook. Verify HTTP
readiness, PostgreSQL, Redis Security and Broker health, lease recovery, and
outbox progress with synthetic traffic. Promote the same artifact digest to
production after staging verifies it. If rollout fails, restore the previous
compatible app, worker and dispatcher artifact together. Schema reversals or
restores require a separately reviewed recovery decision.

## Production settings and readiness

Export `SERVICEFLOW_ENV=production` for Django, the worker, and the dispatcher.
They use the existing `config.settings` entry point and read only injected
configuration. Leave `DEBUG=false`. Use a strong, independently generated
`SECRET_KEY`, explicit `ALLOWED_HOSTS`, and HTTPS `CSRF_TRUSTED_ORIGINS` with
no credentials, paths, or wildcards. Public API authentication keeps the
existing HttpOnly, Secure, SameSite=Lax session and CSRF cookies.

- Set `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, and the intended `DB_PORT`.
  Use a single TCP host matching the server certificate. `DB_SSLMODE` must be
  `verify-full`. Install the approved CA for libpq or set `PGSSLROOTCERT`
  to its path. Provision the production role and review migrations separately.
- Set `ACCOUNTS_REDIS_SECURITY_ENABLED=true`, `REDIS_SECURITY_URL`, and
  `CELERY_BROKER_URL`. Each URL must use authenticated `rediss://` with
  `ssl_cert_reqs=required`. Add `ssl_check_hostname=true` to the TLS broker
  URL query and leave `CELERY_BROKER_READ_URL` and `CELERY_BROKER_WRITE_URL`
  unset. URL-encode credential delimiters. Broker and Security require
  separate Redis instances. If used, `REDIS_CACHE_URL` must point to a third
  instance and meet the same TLS rules. Verify DNS, Redis trust chains and
  ACLs, and Security epoch recovery.
- Provide `OTP_HMAC_KEYS` and `AUTH_DELIVERY_KEYS` as JSON keyrings and set
  `OTP_HMAC_ACTIVE_KEY_ID` and `AUTH_DELIVERY_ACTIVE_KEY_ID`. Set
  `RATE_LIMIT_HMAC_KEY` and `PHONE_OWNERSHIP_HMAC_KEY`. Use an independent
  `NOTIFICATIONS_DEDUPE_KEYS` keyring with `NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID`
  when using notification dedupe. Each value encodes 32 independently random
  bytes in base64. Keep retired key versions available until the affected
  records and messages expire under the rotation policy.
- Delivery is opt-in. Configure `NOTIFICATIONS_DISPATCH_ENABLED` and enable
  email only with an approved SMTP route, TLS or SSL, credentials, and a
  valid `DEFAULT_FROM_EMAIL`. Keep `SMS_ENABLED=false` until a real provider
  is registered. Before enabling public workflows that issue OTPs, verify
  delivery end to end for every supported channel.

Leave `TRUST_PROXY_HTTPS_HEADER=false` by default. Enable it only when the
backend is reachable solely through a trusted proxy that strips or overwrites
client-supplied `X-Forwarded-Proto` and sets it from the actual connection.
Verify HTTPS redirects, cookies, and CSRF through that proxy before rollout.

Keep `SECURE_HSTS_SECONDS=0` until HTTPS works for the intended hostname.
Start with a short duration such as 300 seconds and increase it after verifying
certificate renewal and HTTPS availability. Subdomains and preload are off.
Review them separately before committing other hostnames or preload behavior.
`python backend/manage.py check --deploy` reports the HSTS rollout choices.
Also verify real certificate and dependency readiness in the deployment environment.

## Localization artifacts

Compile the Persian catalog with `make localization-build` and include
`backend/locale/fa/LC_MESSAGES/django.mo` in the backend package. Build the
frontend from its npm lockfile. Its postbuild step packages the local fonts
and licenses, including the Django static inputs. Run `collectstatic` after
that step. Verify the SPA language bootstrap is served from the public
origin, Django HTML responds in both languages, and the proxy preserves JSON
API errors and locale cache headers. See the
[internationalization guide](../architecture/internationalization.md).

Follow the [landing deployment runbook](landing-page.md#public-origin-and-indexing)
for marketing URL precedence, hashed static files, and production indexing.

Review the [Booking operations guide](booking-operations.md) for the append-only history migration, least-privilege database roles, and the maintenance timer. Production admission remains gated on a separately approved Payments integration.

Use the [provider upgrade steps](notification-provider-adapters.md#upgrade-and-rollback) to coordinate delivery processes and preserve historical routes and replay records. Iranian SMS remains separately gated.

Before deploying Tickets, configure private storage, ingress request limits, Security Redis, and the separate fingerprint keyring. Verify the coordinated PostgreSQL and media recovery procedure. See [Ticket operations](ticket-operations.md).
