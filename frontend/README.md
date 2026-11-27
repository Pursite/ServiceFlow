# ServiceFlow authentication frontend

The React SPA publicly offers email/password sign-in, email registration with
code verification, and password recovery by email. The protected `/app` shows
the signed-in placeholder or profile completion prompt based on Django's
session response.

## Phone OTP availability

The phone option remains visible while public phone OTP sign-in, phone-first
registration, and SMS password recovery are paused. The method control
announces availability on focus and shows the same message on hover or tap.
The frontend also gates phone/SMS start, verify, and resend before sending an
API request. Django continues to serve the existing endpoints, and email
verification and recovery remain available.

To re-enable phone OTP, set `phoneOtpPublicEnabled` to `true` in
[`src/features/auth/availability.ts`](src/features/auth/availability.ts), rebuild
the frontend, and reload open clients. This flag ships with the frontend bundle.
The automated tests exercise both flag settings with mocked API responses.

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

Open `http://127.0.0.1:5173/login`. Vite listens on `127.0.0.1:5173` and proxies
`/api` to Django at `http://127.0.0.1:8001` without rewriting the path. Use the
same loopback hostname throughout. The Django landing placeholder remains
available at `http://127.0.0.1:8001/`.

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

The default proxy was checked against the running development server with
an anonymous session GET. The CSRF bootstrap and rejection checks used the
same proxy behavior with an isolated Django process, in-memory sessions,
and a disabled database connection. A matching origin, cookie, and masked
token reached serializer validation. Missing tokens and foreign origins
returned `403 csrf_failed`, and both cookies had the expected flags.
Frontend and browser workflow checks use controlled API responses.

For a future production deployment, serve the built SPA and Django APIs
under one HTTPS origin. Forward `/api/` to Django and configure SPA history
fallback for the React routes. The development Vite proxy applies only to
local development. Django's production cookie and proxy configuration comes
from its existing production settings.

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
| POST | `/api/v1/account/auth/email/verify/` |
| POST | `/api/v1/account/auth/email/resend/` |
| POST | `/api/v1/account/auth/phone/start/` |
| POST | `/api/v1/account/auth/phone/verify/` |
| POST | `/api/v1/account/auth/phone/resend/` |
| POST | `/api/v1/account/auth/password/recovery/start/` |
| POST | `/api/v1/account/auth/password/recovery/verify/` |
| POST | `/api/v1/account/auth/password/recovery/resend/` |
| POST | `/api/v1/account/auth/logout/` |

Django's Locations routes remain under `/api/v1/locations/`.

A code request must return a valid `202` receipt before the verification
step opens. After an accepted resend, the SPA uses the latest challenge ID
and resets only the verification input and related feedback. The
60-second issuance cooldown comes from Accounts policy. A server
`Retry-After` header controls the wait on rate-limited operations.
`expires_in` is an upper bound on code lifetime. The API can return the
same error for expired, invalid, and exhausted codes. An accepted request
acknowledges submission and may produce a delivery. Password recovery
returns the browser to an anonymous session and requires a fresh sign-in.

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

The production assets are written to `frontend/dist/`.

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
