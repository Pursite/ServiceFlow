# ADR 0006 — Redis OTP and the Notifications boundary

## Decision

Use the Redis Security workload as the sole authority for live OTPs and active
rate windows. A bounded PostgreSQL admission journal preserves rate limits
across Redis restarts. The Cache and Celery Broker workloads use separate
endpoints, connection settings, and failure policies.

The existing models and migration remain the deployed foundation. The phase-two
source defines four additional PostgreSQL models for owner review. The Redis
runtime remains disabled while that schema is pending.

## Security admission and recovery

A Redis reservation charges every applicable rate bucket and creates a pending,
expiring permit. PostgreSQL records the admitted operation under a shared lock
on the singleton Security epoch. The service confirms the permit in Redis only
after PostgreSQL commits. A timed-out journal write can spend quota. It cannot
authorize an OTP operation or a password hash check.

A web restart or a reconnect to the same Redis process preserves state. A Redis
restart or readiness marker loss triggers automatic replay of unexpired journal
entries into a new epoch. PostgreSQL serializes recovery against admission and
finalization. Redis scripts fence the new namespace with a short-lived,
boot-local marker. A Redis restart during replay cannot publish a partially
restored namespace. Recovery replays stable operation IDs and original admission
timestamps, preserving quota and cooldown without reopening any OTP.

Use a single dedicated Redis primary with no AOF, snapshots, or automatic
replica promotion. An instance replacement must start empty. Treat suspected
selective key loss or a PostgreSQL restore without a complete admission journal
as an operational incident. Disable sensitive traffic until the recovery source
is trusted. The application sends no Redis security operation to a replica.
All sensitive operations fail closed when the endpoint or journal is unavailable.

The runtime bounds admitted traffic to 10,000 operations per hour across the
Security instance. Rate policies additionally enforce operation-specific limits.
An operator can schedule `prune_security_admissions` after schema review. It
removes only admissions older than the maximum rate window and cleanup margin.
Verify recovery time at the supported cap before enabling live traffic.

## OTP use and database effects

Store only a keyed challenge digest, a keyed recent-code fingerprint, and safe
bindings in Redis. The outbox receives the raw code only through authenticated
encryption. The OTP challenge begins pending and activates only after the
matching delivery commits. A new activation supersedes the previous challenge.
Redis checks scope, expiry, attempts, and bindings in the consume operation.

After acknowledged Redis consumption, fence the epoch and open the PostgreSQL
operation, acquire phone locks in sorted order, compare the phone revision, and
write the unique redemption receipt in the same transaction as the effect.
Purpose-specific Accounts services must lock and recheck account and reservation
state before their mutation. Every trusted phone claim or release must update
the revision using the same canonical identity lock. An ambiguous consume,
commit, or failed finalization cannot start a second mutation or a session
from the same OTP.

## Notifications and migration

Notifications owns transport adapters, rendering, encrypted outbox,
dispatcher, worker claims, and provider attempts. Accounts owns issuance,
eligibility, verification, and all account effects. Celery composition passes
one Accounts guard to the Notifications delivery task for guarded messages.
The dedupe HMAC keyring is independent of the envelope keyring. Dedupe records
outlive transport cleanup so a key cannot silently accept modified content.
Missing envelope keys defer, while malformed or unauthentic ciphertext is
scrubbed from the terminal row.

The existing Accounts migrations stay intact. After owner authorization,
a Notifications schema migration and forward history import will preserve
historical delivery UUIDs and known timestamps without importing active OTPs or
encrypted legacy payloads. Legacy schema retirement has its own approval gate.
