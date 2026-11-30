# ADR 0014 — Localized Django landing and customer navigation

Django renders the marketing document at `/fa/` and `/en/`. Explicit locale
paths control the response and synchronize the existing language preference.
The root uses that cookie for a temporary redirect. React owns authentication,
customer browsing, and the existing application workspaces. The public origin
routes Django paths before SPA fallback.

The landing and authenticated directory project eligible businesses from
`publishable_tenants()`. A list card exposes only the business identity,
localized category and city, description excerpt, and public cover. The public
media and provider APIs recheck eligibility. The browser carries an allowlisted
customer return path through the existing login, signup, and recovery flows.

Demo provisioning is a development-only command. Its reserved identities are
excluded from the shared publication query outside explicit development demo
mode. A dedicated nonnumeric encrypted fixture supports local manual review
while real collection stays disabled. Production submissions and moderation
continue through their normal validations. No schema change supports this
feature.

Public indexing is opt-in. Each language has its own canonical URL and
reciprocal language links. Only marketing pages are included in the sitemap.
The SPA shell sends a noindex directive. The landing has no application bundle
and no shared HTML cache. See the [landing runbook](../engineering/landing-page.md).
