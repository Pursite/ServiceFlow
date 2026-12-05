# Ticket operations

## Deployment configuration

Set `TICKET_MEDIA_ROOT` to an absolute, canonical, dedicated private directory on a quota-limited volume. Production requires the directory to exist, be owned by the application user, and have mode `0700`. Files use mode `0600`. Keep it outside every public, static, frontend, and tenant gallery root, including paths served through ingress aliases. Supply additional web-served directory roots with comma-separated `TICKET_PUBLIC_ROOTS` so the application can reject overlap. Serve the Ticket API and Admin routes through Django. Do not mount the storage folder into the web server’s public file tree. Run `manage.py check --deploy` with the deployment settings.

Set `TICKETS_FINGERPRINT_KEYS` to an injected JSON keyring of distinct base64-encoded 32-byte keys and select `TICKETS_FINGERPRINT_ACTIVE_KEY_ID`. Keep historical key IDs and their original key material available for as long as submissions can replay. Missing historical keys fail closed. Local and isolated test settings can derive a fallback binding from their environment’s Django secret. Production uses the explicit keyring. Back up, retain, and restore the keys separately from PostgreSQL and media. Do not copy real values into source, CI output, or restoration notes.

Enforce a 6 MiB actual request-body limit at ingress on the submission endpoint, including decoded transfer framing and forwarded requests. Buffer and validate size before forwarding, with an ingress request-body timeout. Reject ambiguous framing and ensure every backend route is reachable through this ingress policy. This is especially important under ASGI, where the application server can spool a request before Django handles it. Django bounds the stream again before any multipart parsing. WSGI can see the bytes framed by its gateway. Set trusted address handling at ingress; Tickets uses `REMOTE_ADDR`, never a user-supplied forwarding header. Keep the existing Security Redis instance configured. Maintain the same-origin CSRF and private cache behavior.

Actor, address, and global budgets are 5/30/120 submissions and 3/15/60 image attempts per 15 minutes. Read and attachment budgets are 60/240/1,200 and 30/120/600 per minute, respectively. Security Redis is necessary for request admission. Celery, Redis Broker, and external notifications are not involved.

## Review and maintenance

Grant only the required Django permissions to active platform staff. `tickets.view_ticket` opens the queue. Combine it with `tickets.view_ticket_attachment` for image access, `tickets.review_ticket` for starting review, and `tickets.close_ticket` for closure. A status change uses the current revision and retains its actor and time. No grants are provisioned by this feature.

Run `python backend/manage.py maintain_tickets --limit 100` on a one-minute operational cadence where deployed. Configure scheduling separately. The command rechecks locked, expired detached rows, removes their exact files, and retries storage failures with bounded backoff. It reports removed, deferred, and due-work indicators. Alert on persistent due work, failed writes or reads, and storage usage. Missing files referenced by attached rows need investigation and recovery from backup. Cleanup never removes an attached row or image, and it does not scan or delete unknown files on disk.

Keep access logs, application telemetry and error reporting free of report text, image bytes, names, storage paths, and fingerprints. Alert on outcome counts and request IDs. Use synthetic material for tests and troubleshooting.

## Backup, restore, and retention

Follow the [migration workflow](release.md). Review initial schema and history-trigger SQL, back up the verified development database, and rehearse a restore in a separate disposable target before applying migrations. For deployed Tickets, take a coordinated PostgreSQL and private media snapshot with writes and maintenance paused or under an equivalent consistent snapshot procedure. Protect both backups and restored copies. Rehearse restoring DB, files, permissions, and keyring before relying on them. Attached image bytes must match the database reference. Restore into a private directory before opening ingress. Do not replace missing images or alter audit history automatically.

No routine retention or erasure policy exists yet for Ticket content. Account retirement leaves the history intact, and protected FKs prevent deletion from removing an actor. A future erasure policy needs explicit approval and a compatible historical design. Reversing the initial migrations after use would drop Ticket data and requires a distinct reviewed recovery plan.

See [conversations and review deadlines](../architecture/ticket-conversations.md).

Use the inactive `serviceflow-ticket-maintenance` unit and timer templates. Set the private volume path in the service sandbox to the verified Ticket storage root. The command `maintain_tickets --limit 100` shares a 100-item and ten-second budget between due closures and detached files. Monitor `closed`, `removed`, `deferred` and `due_work_remaining`. Processing every minute limits recording latency. The deadline is authoritative even when maintenance is stopped. Preserve the PostgreSQL dump and a coordinated media snapshot together. Forward migrations preserve existing attachment and history facts.


Backoffice uses the existing maintenance command for assignment as well as
closure and private media. See [assignment and recovery](ticket-assignment.md)
for eligibility, the fairness order, and recovery after a grant change.

Maintenance reports `closure_due` and `media_due` separately. It also
reports whether assignment is enabled and counts active unassigned tickets,
invalid assignments, tickets with a candidate, and unassigned tickets
waiting for a candidate. `actionable_assignments` includes invalid
assignments that need clearing and tickets eligible for assignment, and is
zero when assignment is disabled. `due_work_remaining` combines actionable
assignment, overdue closure, and media work. A false value can coexist with
tickets waiting for a candidate.
