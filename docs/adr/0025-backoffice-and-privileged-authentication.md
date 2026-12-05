# ADR 0025 — Backoffice and privileged authentication

**Status** Accepted for Backoffice Foundation.

Backoffice is the same-origin platform workspace. It composes existing
domain services and scoped projections. Accounts owns the existing support
elevation and a dedicated privileged owner session with an operator-enrolled
TOTP factor. The configured owner identity and Django Admin authentication
remain independent. Sensitive owner actions commit fresh authentication and
the authorized domain mutation together. Detailed enrollment and recovery are
in the [owner runbook](../engineering/owner-authentication.md).

This adds the Backoffice interface described as future work by ADR 0023.
Its safeguards for old support authentication and domain history remain
applicable.
