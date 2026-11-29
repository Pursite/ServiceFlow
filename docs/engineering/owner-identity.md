# Private owner details operations

Keep `OWNER_IDENTITY_COLLECTION_ENABLED=false` until database approval, reviewer provisioning, secret storage, access review, backup validation, and telemetry redaction are complete. Configure `OWNER_IDENTITY_KEYS` as a JSON mapping of approved key IDs to independent base64-encoded 32-byte random keys. Configure `OWNER_IDENTITY_ACTIVE_KEY_ID` to identify the active key. Transfer key material through the secret manager and keep it outside the database, the backup archive, source control, and command logs. Restore key material through the separately secured key backup process.

Accounts stores one AES-GCM encrypted national ID per owner, bound to the account and key version. Names remain on the User table. The owner and authorized staff see only masked values. Grant `accounts.review_owner_identity` only to trained platform reviewers and `tenants.view_tenantlegaldetails` separately to authorized legal reviewers. The moderation permission is independent. Lock down and review these grants regularly. The owner detail review records reviewer, subject, revision, timestamp, and decision. A review of self-reported details provides no government identity verification.

Exclude request bodies and form locals for the identity and legal endpoints from proxy logging, APM, session replay, and diagnostic collection. Backups and database access must be restricted. Identity edits and account name changes invalidate current reviews and return owned published or submitted businesses to draft. Pending invitations remain private during the withdrawal. Accepted memberships are preserved.

For rotation, deploy the keyring with both old and new keys and select the new active key. Verify the target and obtain separate authorization for this write before running an apply command.

```bash
.venv/bin/python backend/manage.py rotate_owner_identity_keys
.venv/bin/python backend/manage.py rotate_owner_identity_keys --apply --expected-key-id '<new-key-id>' --limit 100
```

Repeat authorized bounded batches until the report is zero. Retain prior keys according to approved backup recovery requirements. Lost keys make their affected envelopes unreadable. Retention and deletion periods are pending owner approval. No automatic sensitive-data purge runs.
