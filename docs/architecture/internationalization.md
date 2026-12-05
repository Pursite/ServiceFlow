# Internationalization

ServiceFlow supports Persian (`fa`) and English (`en`). New web visits start in
Persian. Application copy falls back to the English source. Business, account,
address, and service text written by users keeps its original content.
Reference data keeps the fallback defined by its Catalog or Locations contract.

## Language selection

The browser stores a presentation preference in the host-only
`serviceflow_language` cookie for one year. It is available at `/`, uses
`SameSite=Lax`, and uses `Secure` over HTTPS. The SPA reads the cookie before
React mounts and updates it when the user switches. Django-rendered screens
submit the same preference through the CSRF-protected `POST /language/`.
The server redirects to a validated local path with HTTP 303. There is no
account or session property for this preference. The separately hosted
Django Admin has its own cookie.

| Context | Priority |
| --- | --- |
| HTML | Supported preference cookie, then Persian |
| API error messages | Single supported `Accept-Language` value, then preference cookie, then English |
| API reads supporting `lang` | Explicit supported `lang`, then preference cookie, then the endpoint's legacy English or canonical projection |
| New notification | Supported explicit `locale` when the endpoint has that input, otherwise its existing default. Account security notices use request language. |
| Notification resend and worker | Original stored delivery or challenge locale |

Other browser preferences and location settings have no role in language
resolution. The browser sets `Accept-Language` and an explicit `lang` for
reference reads. Localized responses declare `Content-Language`. Middleware
preserves response cache restrictions and varies responses by the inputs used
for negotiation. The ingress must respect `Vary`, query parameters, and
`Cache-Control: no-store`.

## Application copy and presentation

- The Django language disclosure and the single SPA language selector share
  `backend/static/serviceflow/language-selector.css`. The SSR landing uses
  locale links, other Django pages use the existing language POST, and the SPA
  switches in place so forms and return destinations stay mounted.
- Python and Django templates use gettext with English source messages and the
  Persian catalog in `backend/locale/fa/LC_MESSAGES/django.po`.
- React uses the namespaces under `frontend/src/i18n/locales/`. Use stable
  semantic keys, named placeholders, and locale plural rules. Insert authored
  content through React text or a bidirectionally isolated element.
- The backend API registry owns server error text and field meanings.
  `scripts/ci/generate-api-messages.py` exports the safe bilingual lookup used
  in the SPA, including specific cases sharing one wire error code. Keep
  field paths, error codes, status, and headers stable. UI-only guidance and
  network failures live in React resources.
- Choose `dir="auto"` for authored natural language and isolate technical
  values with `dir="ltr"` or bidi isolation. Use CSS logical properties and
  preserve focus order. Locale switches must keep the same forms and
  operation state.
- Date display uses Gregorian calendar formatting in both languages and the
  surface's timezone policy. Localize display numbers without altering
  canonical inputs, exact prices, IDs, currencies, or timestamp values.
- Public Django HTML and React use locally bundled DM Sans and Vazirmatn.
  Their SIL Open Font License notices travel with the packaged artifacts.

## Errors and infrastructure

Django's 400, 403, 404, 500, and CSRF handlers select HTML or structured JSON by
the application route. The HTML fallback uses a small template without
authenticated state or database queries. React handles unmatched routes,
rendering errors, and network failures in its current language. Keep API
paths routed to Django and preserve their JSON responses at the proxy.
Errors generated entirely at ingress need separately deployed proxy copy.

## Adding translations

Use `gettext_lazy` for declarations and `gettext` or `ngettext` for runtime
copy. Keep CLI and diagnostic logs in English. Mark user-visible additions in
Django templates with the `i18n` tags. Add matching English and Persian React
keys together. Preserve placeholder names and avoid piecing together
sentences from translated fragments. Test both directions with mixed-language
content.

From the repository root, after installing GNU gettext:

```sh
(cd backend && "$PWD/../.venv/bin/python" manage.py makemessages -l fa --no-location --no-wrap --ignore='*/migrations/*' --ignore='tests/*')
make localization-build
.venv/bin/python scripts/ci/generate-api-messages.py
make localization-check
npm --prefix frontend run check:i18n
```

Compile the backend catalog for development, test, and deployment. Commit the
source PO and generated frontend registry. Generated MO files and copied font
assets belong in the build and deployment packages. Run the frontend build
before Django `collectstatic` to package the site's local fonts.

Tickets uses the `tickets` React namespace and backend gettext for category, status, and error labels. Submitted descriptions are preserved as plain text in their original language. See the [Tickets API](../api/tickets.md).

See [ticket conversations](../architecture/ticket-conversations.md) and [reporting and authorization](../architecture/reports.md) for the corresponding API, localization, and verification contracts.


Backoffice includes a separate React locale namespace for management
interfaces. Ticket category and conversation role labels reuse Tickets
strings. Use Tehran reporting boundaries and preserve the original direction
of customer and support text.
