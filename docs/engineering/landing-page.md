# Landing page development and deployment

The landing is rendered by Django templates. Keep markup in
`backend/templates/landing.html` and its partials. Edit scoped colors, type,
spacing, shadows, and motion in `backend/static/serviceflow/landing/v2/landing.css`.
The full-width frame uses a four-percent desktop gutter and bounded text
measures. The deferred script enhances scroll reveals and image fallback.
Initial HTML remains visible with JavaScript disabled.

## Local preview

Use the existing native development services and reviewed schema.

Set `DEBUG=true` in the ignored root `.env` for Django's local static file
serving. To show the six approved synthetic businesses, also set
`LANDING_DEMO_ENABLED=true`. Restart Django after changing either setting.
Vite uses the same Django settings through its API and page proxy. Run the
seed dry run below if the showcase is still empty.

From the repository root:

```sh
npm --prefix frontend ci
npm --prefix frontend run package:fonts
make localization-build
make run
```

In another terminal, run `npm --prefix frontend run dev`. Open
`http://127.0.0.1:5173/fa/` or `http://127.0.0.1:5173/en/` to follow links into
the React app. Django also serves the landing directly at
`http://localhost:8001/en/` and passes its customer and sign-in links to Vite
on the same hostname. The root uses the current language cookie. Use the
`127.0.0.1` frontend URL when also signed in to Admin on `localhost` so the
browser keeps the two sessions on separate hostnames. If the standard ports
are occupied, run Django with
`DEBUG=true .venv/bin/python backend/manage.py runserver 127.0.0.1:8011`
and Vite with
`SERVICEFLOW_DJANGO_PORT=8011 npm --prefix frontend run dev -- --port 5183`.
The alternate preview is on port 5183.

## Seed and cleanup

The manifest at `backend/apps/tenants/data/demo_tenants.json` describes six
fictional studios. The key determines a permanent reserved tenant UUID,
localized marketing text, category slug, Iranian province/city source IDs,
static cover key, fictional address, and initial provider offering. Seed after
the Iranian and global catalogs are already published. The demo command
performs no geographic writes and sends no notification.

For the reviewed development target, first set `REVIEWER_ID` to the local staff
account PK with both moderation permissions. Keep real identity collection
disabled and retain the existing owner-details key configuration.

```sh
export SERVICEFLOW_ENV=development
.venv/bin/python backend/manage.py seed_demo_tenants --dry-run \
  --expect-host 127.0.0.1 --expect-port 5433 --expect-database serviceflow \
  --expect-role armin --reviewer-id "$REVIEWER_ID"
.venv/bin/python backend/manage.py seed_demo_tenants --apply \
  --expect-host 127.0.0.1 --expect-port 5433 --expect-database serviceflow \
  --expect-role armin --reviewer-id "$REVIEWER_ID"
```

A repeat apply verifies the existing fixtures without modifying them. To
remove the six synthetic tenants, add `--cleanup` to a dry run, review the
scope, then run the authorized cleanup with `--cleanup --apply`. The command
checks ownership and relations, then deletes only the provisioned tenant
graph in one transaction. It retains the reserved account and its synthetic
review history to avoid unrelated account cascades. The public query
excludes demo UUIDs outside development demo mode, including copied records.
The demo owner qualifies through the existing permanent-email and password
rule using a reserved address and a generated password that is discarded.

## Public origin and indexing

Serve `/`, `/fa/`, `/en/`, `/language/`, `/robots.txt`, `/sitemap.xml`,
`/api/`, and Django static resources on the public HTTPS origin before SPA
fallback. Route only known React application paths and their assets to the
SPA build. Return a real 404 for unknown public paths. Keep Admin on the
existing restricted origin. Serve the hashed `collectstatic` assets with
immutable caching and run font packaging before collection. Keep the SSR
HTML out of shared caches.

Set `PUBLIC_SITE_ORIGIN` to the full HTTPS public origin, matching an explicit
host in `ALLOWED_HOSTS`. Enable `PUBLIC_INDEXING_ENABLED=true` only for the
approved production site. The sitemap lists the two canonical marketing
pages. The application shell is noindex and customer destinations require
a session. Keep staging access restricted and indexing disabled. The SEO
renderer does not build URLs from request Host or forwarded headers.

## Artwork

The landing hero and six demo photographs were generated individually with
the built-in OpenAI ImageGen tool. Each presents a fictional contemporary
interior without branding, signage, people, vintage furniture, or rugs.
The source briefs called for photoreal architectural editorial photography
with coherent proportions, modern furnishings, and a palette of stone,
cream, charcoal, and subtle olive. The individual scene briefs were:

| Asset | Image brief |
| --- | --- |
| `hero-*.webp` | A luxury barbershop photographed at eye level with three graphite hydraulic chairs, floating workstations, backlit rectangular mirrors, and daylight through full-height glazing. |
| `olive*.webp` | A contemporary grooming studio with olive chairs, backlit mirrors, pale travertine, and steel grooming equipment. |
| `verde*.webp` | A modern barbershop with graphite chairs, olive-gray panels, terrazzo, and linear lighting. |
| `bloom*.webp` | A contemporary beauty salon with cream styling chairs, white quartz, and soft daylight. |
| `balance*.webp` | A premium massage room with one modern table, cream linens, seamless stone, and concealed lighting. |
| `form*.webp` | A private training studio with a cable station, dumbbell rack, rubber flooring, and an olive bench. |
| `sage*.webp` | A modern wellness lounge with modular seating, translucent glazing, and pale stone. |

The images, stylesheet, and script are served locally from
`backend/static/serviceflow/landing/v2/`. The new URLs let returning browsers
load the refreshed artwork and hero styling even if they cached the original
unversioned assets.
The hero uses 560, 720, 960, and 1440 pixel WebP variants. A 1200 by 630 crop from
the same photograph supplies the share preview. Each synthetic cover uses
360, 720, and 1200 pixel WebP variants. Tenant-uploaded production covers
use their existing media URLs. DM Sans and Vazirmatn retain their packaged
SIL Open Font License attribution.

## Review

Check Persian RTL and English LTR independently from 320 through 2560
pixels. CSS handles the restrained hero entrance and the showcase reveals
still work on mobile. Reduced-motion and JavaScript-disabled checks should
retain content and navigation. Record
desktop and mobile screenshots, layout checks across the supported widths,
and Lighthouse lab results separately from field Core Web Vitals.
