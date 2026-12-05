# Backoffice operations

Backoffice shares the React build with the public application. In local
development, Vite serves `/backoffice/` routes and proxies `/api/`. A production
review must configure the SPA fallback for `/backoffice/*` after exact Django
Admin, REST API, public landing, static and private media routes. Documented
production changes require separate authorization.

Keep owner and support privileged flags off by default. Follow the
[owner authentication runbook](owner-authentication.md) and
[support setup](support-authorization.md) before activation. Configure private
media and backup, verified email OTP delivery, HTTPS, Security Redis, trusted
ingress addresses, and correct production cookie paths. Backoffice neither
renews sessions on polling nor transfers authentication to Django Admin.

The active ticket view refreshes every 15 seconds, pauses while hidden and
honors `Retry-After`. Non-ticket pages load on demand. Support sessions can
expire while a member remains operationally eligible for assignment.
Investigate request-budget saturation before raising limits. Keep response
bodies, authentication factors and case tokens out of telemetry.

Back up the PostgreSQL data and private media together. Keep backups private,
checksum and rehearse restoring before schema changes. An existing image
reference must continue to resolve to its retained sanitized file. The legacy owner authenticator table is removed by a guarded forward migration. Existing active tickets are recovered
by maintenance only after activation. Review the [assignment runbook](ticket-assignment.md)
for workload and recovery monitoring.

Successful sensitive disclosures are not individually tracked. Operational
records contain authentication/security events, grant, assignment and Ticket
history, and current unread position. Handle suspected abuse through the
existing security process. Withdrawal and bank settlement development remains
deferred at the developer's request.
