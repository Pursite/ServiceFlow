# 0012 Persian and English internationalization

## Decision

Use Persian as the default web language and English as the translation
fallback. Django and React share a validated host-only language cookie.
Preserve the legacy projection for bare API reference reads and the explicit
`lang` values already supported. The SPA supplies the selected language on
requests, and Notifications persists and honors an explicit delivery locale.

Retain Gregorian calendar display and exact machine values in both languages.
Support RTL through document direction, logical CSS, and mixed-direction
isolation.

## Consequences

Language changes require no database schema or user state changes. Django
owns human-readable API error text, with a verified frontend copy for feedback
that stays visible during language switching. Deployments must package
compiled gettext resources and the locally hosted fonts. Each new surface
must verify its keyboard, layout, and interpolation behavior in both
directions.

See [Internationalization](../architecture/internationalization.md).
