# ADR 0015 — Iran market and medical appointments

## Decision

Use whole toman in `StaffService.price_tomans` and the fixed unit `TOMAN`.
Toman is an application denomination. API amounts are canonical integer
strings, and zero is allowed. The maximum is 999,999,999 toman, derived from
the previous 999,999,999,999-minor-unit IRR limit at exponent two. Price
and duration overrides retain the existing owner authorization. New
monetary audit changes include the explicit unit. Historical audit data
keeps its original meaning.

Carry legacy amounts forward only when a stored IRR amount divides exactly
by `10 ** (exponent + 1)`. The six demo offerings convert from 75,000,000
stored minor units at exponent two to 75,000 toman. Expand, reconcile, then
drop the old columns and tenant selections. Legacy create requests are
accepted solely for exact authorized replays of existing creation keys.
See the [cutover runbook](../engineering/tenant-service-catalog.md#iran-market-cutover).

The account, OTP and invitation market uses Iranian mobiles in E.164.
Public business contacts also accept valid Iranian fixed lines. The
generic notification transport retains provider-neutral E.164 contracts.
Locations keeps the published Iranian catalog and historical provenance.
Business-local time uses `Asia/Tehran` through IANA rules. Timestamps remain UTC.

Medical & Dental uses Catalog professions and appointment templates. The
tenant declares a facility type and compatible specialties. Owner-assigned
staff professions and provider-owned offers remain separate. The platform
review, existing owner identity and address checks, and active specialties
gate visibility. Approval is limited to enabled development and isolated
test settings. Catalog changes that invalidate an approved medical tenant
withdraw publication and require review again.

## Production prerequisites

The product convention is one toman per ten current rials. Article 58 of
Iran's Central Bank Act defines a separate redenomination and transition.
Before launch, confirm the official timeline, required labeling, tariffs,
and the exact external settlement denomination. Future booking snapshots
carry the amount and TOMAN unit. Any external conversion belongs at a future
payment integration boundary. [Article 58 amendment text](https://hoghogh.ai/laws/قانون-اصلاح-بند-الف-ماده-۵۸-قانون-بانک-مرکزی-جمهوری-اسلامی-ایران/1)

The medical taxonomy supports outpatient appointment selection. Production
launch requires separate facility and practitioner verification policies,
renewal and scope checks, and an applicable privacy, tariff and advertising
review. Platform moderation makes no professional credential claim.
Future booking access and retention designs must treat a medical appointment
as sensitive, with neutral notifications and no appointment details in
general logs or analytics. [Iranian Medical Council directory](https://membersearch.irimc.org/)

This decision supersedes the currency configuration in ADR 0011. The
provider-owned service and future booking consistency rules continue to apply.
