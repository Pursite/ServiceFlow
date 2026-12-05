# ADR 0027 — Shared owner credentials and isolated management sessions

**Status** Accepted.

The developer selected the configured Django superuser's existing
username and password for Backoffice. This supersedes the owner TOTP
decision in [ADR 0025](0025-backoffice-and-privileged-authentication.md).
The owner Backoffice session remains independent, versioned and fixed at
15 minutes. A current password check authorizes sensitive owner actions.
Support retains password and email-code elevation.

A forward migration drops the obsolete authenticator table only when empty.
Historical migrations and protected command and security audit records remain
part of the history. Password-only authentication reduces protection against
stolen credentials. Production Security and Release includes reviewing
stronger privileged-access controls.
