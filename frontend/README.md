# ServiceFlow frontend

Email/password signup and sign-in open a session without an OTP. The SPA
confirms that session before opening `/app`. Its Account Security panel supports
email edits and ordinary password changes with the current password, plus
optional email verification to enable Email Recovery.

## Phone OTP availability

The Phone OTP Login and Signup option is visible and unavailable by default.
To enable those two public flows, set `phoneOtpPublicEnabled` to `true` in
[`availability.ts`](src/features/auth/availability.ts) and rebuild the frontend.
Phone Recovery is independent. Forgot Password reads configured Email and
Phone availability from Django. Each eligible verified contact can be used
when its route is available. Users with neither verified contact cannot
self-recover. See [delivery setup](../docs/engineering/authentication-delivery.md).

## Local development

Use Node.js 22.13+ or 24.x and npm. Configure Django and its native local services
using the [backend development guide](../docs/engineering/development.md).
Run Django and Vite in separate terminals from the repository root.

```bash
make run
```

```bash
npm --prefix frontend ci
npm --prefix frontend run dev
```

Open `http://127.0.0.1:5173/`. Vite listens on `127.0.0.1:5173` and proxies
the Django page, localized landing URLs, API and landing assets to
`http://127.0.0.1:8001` without rewriting their paths. Open Django Admin separately at
`http://localhost:8001/admin/` so the browser keeps the Admin cookie off the
public SPA host. Different ports on one hostname share the cookie boundary. See the
[landing runbook](../docs/engineering/landing-page.md) for demo provisioning and routing.

### Proxy, cookies, and CSRF

Vite's `changeOrigin: false` preserves `Host: 127.0.0.1:5173` and forwards
`Origin: http://127.0.0.1:5173` unchanged. Django accepts the host using the
development `ALLOWED_HOSTS=localhost,127.0.0.1` configuration. Django's
same-origin comparison succeeds with an empty `CSRF_TRUSTED_ORIGINS` list.
This setup uses `HttpOnly`, `SameSite=Lax` cookies for the CSRF secret and
session. Development HTTP has the Secure flag off, and Django's development
session cookie expires when the browser closes.

The client includes credentials on all Accounts requests. Before its first
unsafe request, it calls the CSRF bootstrap and stores the masked response
token in memory for the `X-CSRFToken` header. It refreshes the token after
successful cookie-rotating operations and confirms the session with Django
before rendering a protected route. An explicit CSRF rejection can cause one
retry after a fresh bootstrap. Ambiguous failures trigger a session check
without replaying the mutation.

In production, serve the SPA and public API on one HTTPS hostname and
Django Admin on a separate HTTPS hostname. Restrict Admin routes at ingress,
keep the session and CSRF cookies host-only, and configure trusted proxy
headers and explicit hosts. The Vite proxy is for local development.

## Accounts API

These paths are relative to the SPA origin. The
[Accounts API reference](../docs/api/accounts.md) and Django's
`/api/v1/schema/` describe the request and response bodies.

| Method | Path |
| --- | --- |
| GET | `/api/v1/account/auth/csrf/` |
| GET | `/api/v1/account/auth/session/` |
| POST | `/api/v1/account/auth/login/email/` |
| POST | `/api/v1/account/auth/register/email/` |
| POST | `/api/v1/account/auth/phone/start/` |
| POST | `/api/v1/account/auth/phone/verify/` |
| POST | `/api/v1/account/auth/phone/resend/` |
| GET | `/api/v1/account/auth/password/recovery/options/` |
| POST | `/api/v1/account/auth/password/recovery/start/` |
| POST | `/api/v1/account/auth/password/recovery/verify/` |
| POST | `/api/v1/account/auth/password/recovery/resend/` |
| POST | `/api/v1/account/auth/password/recovery/complete/` |
| POST | `/api/v1/account/auth/logout/` |
| GET | `/api/v1/account/me/` |
| POST | `/api/v1/account/me/email/change/` |
| POST | `/api/v1/account/me/email/ownership/{start,resend,verify}/` |
| POST | `/api/v1/account/me/password/change/` |
| POST | `/api/v1/account/me/reauth/phone/{start,resend,verify}/` |
| POST | `/api/v1/account/me/password/set/` |

Django's Locations routes remain under `/api/v1/locations/`.

A code request must return a valid `202` receipt before the verification
step opens. After an accepted resend, the SPA uses the latest challenge ID
and resets only the verification input and related feedback. The
60-second issuance cooldown comes from Accounts policy. A server
`Retry-After` header controls the wait on rate-limited operations.
`expires_in` is an upper bound on code lifetime. The API can return the
same error for expired, invalid, and exhausted codes. An accepted request
acknowledges submission and may produce a delivery. Password recovery
opens the password form after OTP verification. The short-lived proof authorizes
a single reset and the SPA returns to Login after completion.

Verification receipts, OTPs, passwords, and masked CSRF tokens stay in
memory. Refreshing the page restores the cookie-backed session and
restarts any in-progress verification.

## Frontend checks

```bash
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build
```

The production assets are written to `frontend/dist/`. The required frontend
CI job runs the same checks on Node 24.

## Shared visual asset

[`src/assets/auth/wellness-studio.webp`](src/assets/auth/wellness-studio.webp)
is original artwork generated with OpenAI's built-in image generation tool
for ServiceFlow. The attached design was used as a composition reference
and the generated output was encoded as WebP. One image is rendered by
`AuthLayout` for every desktop and tablet authentication state. Mobile keeps
the wordmark and the same form card with the image hidden.

Generation brief: “Generate one portrait 2:3 high-end editorial photograph
for ServiceFlow's wellness authentication hero. The attached six-panel
design is a mood and composition reference only. Produce only the interior
photograph, no card, graphic, interface, lettering, logo, border, people or
watermark. A calm premium personal services studio with a warm ivory
plaster wall, a softly lit architectural arch at right and broad diffuse
daylight and gentle window shadows. Keep the entire upper 65 percent of
the image light cream and very low contrast for left-aligned dark text to
overlay. Confine the main subjects to the bottom third: a cream stone
plinth in foreground with two plush folded ivory towels and a single
small glowing candle in a clear glass cup, leafy muted green potted pothos
entering from extreme bottom left, and a textured understated sage
upholstered bench and cushions low on the right. Soft natural morning
light, believable materials, quiet muted sage and warm cream palette,
closely follow the attached reference's photographed background
arrangement.”

## Service configuration and public menu

The business workspace includes **My Services** and scoped **Provider
Services**. The public menu at `/businesses/:tenantId/services` loads providers
before offerings and requires an eligible public session.
Guest return destinations are allowlisted and survive refresh, signup, and
password recovery. The existing API client handles
session assurance and CSRF. Offering revisions are sent in quoted
`If-Match` headers. Creation retries reuse the key for the same form
submission. See the [provider guide](../docs/product/provider-services.md).

## Appointment views

The authenticated appointments route shows customer and provider history.
The business workspace shows scoped operational summaries. The assigned
provider can see the current customer name on previously confirmed appointments.
Preview holds are available only when development or isolated test settings
permit them. See the [Bookings API](../docs/api/bookings.md).

## Persian and English

The public SPA defaults to Persian RTL. The language switcher keeps the current
route, session, and in-progress forms. Use the existing i18next namespaces and
logical CSS properties for new screens. Keep technical inputs and identifiers
LTR and preserve authored text. Run `npm run check:i18n` with the existing
frontend checks. See the
[internationalization guide](../docs/architecture/internationalization.md).

Backoffice routes under `/backoffice/` use the same Vite application and
same-origin API proxy. Role-specific sign-in and privileged cookies are
described in the [Backoffice operations guide](../docs/engineering/backoffice-operations.md).

## Interface architecture

The customer and business routes use the product shell. Its navigation links
to existing workspaces and settings. Business sections use a capability-checked
`section` query parameter so refresh and browser history keep the selected
section. Backoffice uses its own role-specific shell and preserves the existing
owner and support sessions. Django serves the localized marketing pages with
templates and static assets. Django Admin stays on its separate hostname.

The shared design tokens live in
[`design-tokens.css`](../backend/static/serviceflow/design-tokens.css).
Reusable page headers, the wordmark and confirmation dialogs live in
[`src/components/ui`](src/components/ui). Feature components still own data,
forms and mutations. Keep semantic colors and status text together, use
logical spacing, and check keyboard interaction at narrow widths.

Vite loads screens and language catalogs on demand. The active catalog is
ready before the application renders. Switching languages keeps the current
route and mounted form. Use the existing Tehran and money formatters for
dates and amounts returned by the API.

### Interface verification

```bash
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run check:i18n
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend audit --audit-level=high
make check
```

Open the development app at `http://127.0.0.1:5173/` and technical Admin at
`http://localhost:8001/admin/`. Check both languages, narrow and wide layouts,
keyboard focus, cancellation confirmations, direct entry and browser history.
Use only disposable PostgreSQL targets and synthetic fixtures for mutations,
privileged test sessions and fake payments.
