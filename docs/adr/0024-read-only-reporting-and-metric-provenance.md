# ADR 0024 — Read-only reporting and metric provenance

**Status** Accepted.

Reports projects scoped operational data through PostgreSQL and explicit serializers. Authorize before aggregate, grouping or pagination. Use independent source queries to avoid multiplication across one-to-many relations. Keep verified and applied payments separate, require valid funding provenance for real-money flow, and reuse Wallets' current accounting balances. Support performance follows actual replies and lifecycle events.

The first version uses the existing database and Django ORM. It adds no separate report storage, warehouse, scheduled aggregation or report cache. See the [architecture](../architecture/reports.md) and [query guide](../engineering/reporting-queries.md).
