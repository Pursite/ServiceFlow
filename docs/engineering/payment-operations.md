# Payment operations

## Schema and roles

Verify the PostgreSQL identity and migration history. Run the exact-one-owner preflight. Compare application records, original hold deadlines, wallets, balances and financial history across the private verified backup, restored migration rehearsal, and reviewed development migration. Keep historical migration files immutable. Use the migration-owner role for DDL and distinct runtime principals for authenticated web, callbacks, external verification, and financial application. Never grant runtime roles table ownership, membership in the migration role, DDL, TRUNCATE, or unrestricted ledger writes.

The verifier uses separately injected PostgreSQL credentials and the original gateway profiles. Grant external receipt issuance to that trusted process. The web role can execute the local-only receipt wrapper in the authenticated wallet checkout transaction. Direct evidence, receipts, and wallet postings require typed SQL sources. The callback privilege is limited to recording normalized signals. The maintained worker needs both verifier and application duties when it runs the combined command. Use narrower role grants for independent deployment processes. [Isolated privilege assertions](../../scripts/ci/payment-runtime-grants.sql)

Suppress ingress access and error logs, tracing, referrers and analytics for raw payment callback query strings, callback path tokens, and redirect destinations. Use only internal IDs and normalized outcome counts in restricted operational diagnostics.

## Maintenance and recovery

```sh
.venv/bin/python backend/manage.py maintain_payments --limit 100
.venv/bin/python backend/manage.py reconcile_payments
```

The first command requires the separately configured verifier environment. It claims bounded due work and applies verified receipts transactionally. The second command is read-only and reports discrepancy counts. Retain immutable evidence and investigate overdue verified receipts, unresolved initiation, missing profiles, or duplicate provider transaction identities. Restore the original profile or credentials when appropriate and rerun the original work. No callback absence or bounded inquiry omission establishes failure. Confirm processing through the receipt disposition and journal.

The repository includes inactive timer and service templates. They do not activate any host service. For suspected provider incidents, disable new initiation with `PAYMENTS_ENABLED=false`, retain reconciliation capabilities and historical secrets, and preserve the original work. During rollback, keep payment tables and queue processing available whenever external payments could still arrive. Any data restore after actual financial issuance requires separate authority and reconciliation against provider and ledger records.

Synthetic processing is permitted only with test settings and the verified disposable `serviceflow_test_payments` target. Use no real provider calls during tests. A real gateway implementation does not enable checkout or change the Wallets withdrawal boundary. [ZarinPal configuration](zarinpal-adapter.md)

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.
