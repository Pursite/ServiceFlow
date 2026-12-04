# Wallet operations

## Schema application and roles

Verify the target and current migration history. Review Wallets and payout
migration SQL before applying. Back up into an access-restricted directory,
verify the checksum and archive listing, and rehearse a restore in a verified
disposable PostgreSQL database. A fresh migration and the restored database
must both reach the new migration leaves. Compare wallet counts with User and
Tenant counts and check that newly provisioned balances and posting counts are
zero. Preserve all earlier data. Wallet migrations containing audit
protections are forward-only. Use an authorized restore for rollback.

Separate the migration owner and runtime database role in production. The
runtime needs reads and only its reviewed typed posting and notice operations.
It receives no direct ledger/history writes, evidence issuance, TRUNCATE, DDL,
or function ownership. The privileged wrappers take source identifiers and
derive postings from PostgreSQL records. Limit application grants to the
specific enabled operations. The isolated `serviceflow_test_wallets` lane
exercises a separate role. Deployment grants require separate owner approval.

## Private payout data

Enable natural-person collection only with the separately injected
`TENANT_PAYOUT_COLLECTION_ENABLED`, `TENANT_PAYOUT_KEYS`, and
`TENANT_PAYOUT_ACTIVE_KEY_ID`. Keys must be distinct from other security
keys. Keep historical key IDs readable for all current encrypted data and
protected backups. Choose a new active key for new submissions, retain old
keys until reviewed replacement or re-encryption is complete, and verify
decryptability during restoration. Store encryption keys apart from the
database and backup. A masked reviewer compares the Sheba from independent
bank evidence. Legal entities cannot submit a payout account in this release.

## Maintenance and incidents

The repository includes inactive `serviceflow-wallet-maintenance` unit and
one-minute timer templates. Activate them only with deployment authorization.
For native development run:

```sh
.venv/bin/python backend/manage.py maintain_wallets --limit 100
.venv/bin/python backend/manage.py reconcile_wallets
```

Maintenance reclassifies matured deposits, queues overdue notices, expires
obsolete reminders, and relays eligible notices. The six-hour reminder opens
42 hours after cancellation and closes at the 48-hour deadline. Redis and
the encrypted Notifications worker deliver verified email outside domain
locks. In-app notices remain accessible through authorized wallet views.
No external delivery time is guaranteed.

An interrupted batch can safely rerun. Review operation outcome counts,
missed due work, lock timeouts, expired notices, evidence references, and
existing Notifications failures. The 48-hour booking restriction still applies
during an outage. Deposit funds stay reserved until a release journal posts.
The maintenance command never settles debt. Reconciliation is read-only and
exits nonzero on discrepancies. Preserve logs, evidence, and related ledger
records for investigation without exposing payout values or appointment
details. Payments owns external verification and funding orchestration. [Tickets](../architecture/tickets.md) records informational support requests and has no financial or deposit-release authority.

See the [Payments architecture](../architecture/payments.md) for the current checkout, funding, and production activation boundary.

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.
