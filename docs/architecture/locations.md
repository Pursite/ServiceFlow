# Iranian geographic catalog

Locations retains the Country → Region → City hierarchy. Iran (`IR`) is the only selectable country. Iranian provinces are Regions and real cities are Cities. Cities keep stable UUIDs. Published rows carry an upstream identity and city rows also retain the source county and district IDs for disambiguation. The source's administrative boundaries and labels are preserved. No urban-zone records are imported as cities.

Public selectors and transactional preference and business-address writes check the Iranian hierarchy, activation, and imported source identities. A saved preference whose city is no longer selectable returns an unavailable state and the previous save timestamp. Its historical reference remains until the owner chooses a new location or clears the preference. A business with an unconfirmed or unavailable address must reconfirm it before publication.

The operational timezone for every business address is `Asia/Tehran`. Language and geographic selection remain independent. Persian search folds Arabic and Persian Yeh and Kaf, whitespace, and half-spaces. English search is case-insensitive. Localized names are selected without altering stored identities. English names come from a separately reviewed supplement with explicit provenance and fall back to the Persian canonical value in legacy representations.

See the [dataset and cutover runbook](../engineering/iran-locations-cutover.md) and [API contract](../api/locations.md).

Publication withdraws geographically invalid businesses within the catalog transaction. The separate cleanup command persists a release-bound primary-key checkpoint and checks a transactional geography revision, so a resumed run stops if geographic tables changed outside that run.
