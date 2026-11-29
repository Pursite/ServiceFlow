# ADR 0013 — Iranian geography and private owner details

Keep the existing Country, Region, and City hierarchy. Publish the pinned Iranian source through a checksum-verified operator command with a separate reviewed pruning phase. Keep protected historical references and preserve identifiers through reviewed crosswalks. Data rights and target authorization are operational release gates.

Use one private encrypted owner identity per account because an owner may operate multiple businesses. Reuse account names and invalidate publication on identity changes. Business legal classification is independent of Solo and Team mode and belongs to a private tenant record. A structured confirmed Iranian postal address and current manual owner-details approval are required for publication. The source geographic schema expansion, data cutover, and coordinate removal have distinct approvals.

See the [cutover runbook](../engineering/iran-locations-cutover.md) and [identity operations](../engineering/owner-identity.md).

Operational follow-up. Geographic invalidation withdraws affected approved and pending-review tenants through the existing audited draft transition. Cleanup approval binds one release and database to a maximum per-table scope. A transactional change counter and keyset checkpoint support safe resumption.
