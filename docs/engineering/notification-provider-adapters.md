# Add or switch a Notifications provider

## Add an SMS or email adapter

1. Implement the existing typed SMS or email protocol within
   `backend/apps/notifications/adapters/`. Accept a validated configuration.
   Keep transport construction, endpoint and TLS policy, authentication,
   request formatting, and response mapping in the adapter.
2. Add provider-specific validation to the Django configuration boundary and
   register the family, channel, allowed environments, constructor, operational
   identity, and capabilities in the Notifications registry. The registry
   constructs only code-owned registrations. Keep credential fields out of
   representations and exception messages.
3. Declare the supported markets, message purposes, and locales. If the route
   requires approved templates, use a local preparation callback to map a
   logical template and locale to a configured provider identifier and
   permitted variables. Preserve the message ID, destination, logical
   template, and locale. Reject missing mappings before submission.
4. Describe accepted, definitive rejection, retryable rejection, and uncertain
   outcomes using the provider's documented contract. A success status by
   itself is insufficient evidence of acceptance. Only declare idempotency
   when repeated use of the same delivery UUID and payload is guaranteed within
   a known scope and lifetime. Include that scope in the profile identity.
5. Exercise the adapter with fake or mocked transports. Cover missing
   configuration, unapproved destinations or templates, response validation,
   TLS failures, timeouts, redaction, route switching, and reconciliation
   behavior. Business applications keep their existing Notifications calls.

Keep all external I/O after the worker's durable attempt start, outside domain
locks. A preflight, configuration validator, constructor, or preparation
callback must perform no external I/O. Provider-specific transport effects
cannot bypass the final owning-domain guard.

## Change defaults and rotate credentials

Use the channel's existing environment settings for its new default. If older
deliveries still need the old settings, put that configuration in
`NOTIFICATIONS_RETAINED_PROFILES`. A retained entry has exactly `provider` and
`settings`. The provider is the allowed family name, such as `twilio-sms` or
`smtp-email`. A default with the same identity already serves the recorded
route. Duplicate profile identities are rejected.

Inject credential-bearing JSON through the deployment secret mechanism.
Use no raw profile contents in a runbook, diagnostic log, shell command, or
support message. The bounded schema is documented in
[delivery settings](authentication-delivery.md). An administrative Django
shell can inspect `settings.NOTIFICATION_PROVIDERS.profiles.keys()` to list
opaque configured tokens. Compare the old and new identity before replacing
credentials. Rotating a secret for the same verified provider principal and
idempotency scope keeps its token. A change to the operational identity
requires retaining the old separate profile while its eligible rows drain.

## Upgrade and rollback

1. Inventory live route names and verify the corresponding original settings
   through deployment records. To process a live bare legacy route, set
   `NOTIFICATIONS_LEGACY_ROUTE_PINS` to a JSON object mapping that exact name
   to its verified configured token in the same family. Leave unverifiable
   routes unmapped. They defer and expire under the existing policy.
2. Pause old API producers, dispatcher, workers, and maintenance processes
   before starting new writers. Restart the processes together with matched
   configuration and envelope and fingerprint keyrings. Verify route
   inventory, guards, and lease recovery with isolated traffic before release.
3. Preserve retained profiles and legacy pins until relevant live work has
   drained. The worker never substitutes the current default for a missing
   historical token. Preserve old fingerprint keys while records still
   reference them. Do not edit historical delivery, attempt, or fingerprint
   rows as part of a switch.
4. Before new-format writes, the previous release can resume with its original
   configuration. After new-format writes, use a rollback build retaining the
   new route and fingerprint readers, or pause affected processing until a
   compatible release is available. The old release cannot resolve new tokens
   or verify v2 fingerprints. Do not reroute uncertain submissions or discard
   dedupe records to work around an incompatible rollback.

Production delivery and all provider onboarding require separate
deployment authorization. Development and tests use safe synthetic routes.
