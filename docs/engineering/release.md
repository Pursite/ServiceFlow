# Release candidate preparation

The repository owner, `Pursite`, dispatches or reruns **Prepare release candidate** on `main` for a
version such as `v0.1.0`. Update `pyproject.toml` through a reviewed PR first
when the version changes. The workflow verifies that the dispatched SHA is
current `main`, that the latest matching push CI run passed its required gate,
and that an existing tag of the same version, if present, resolves to the
same commit.

Download the private Actions artifact. It contains a deterministic source
archive, `SHA256SUMS`, a manifest with version, source SHA and CI run
attempt, and draft release notes. Verify with `sha256sum -c SHA256SUMS`.
Review the notes against the actual commit range. The archive includes
source, docs, license and dependency locks. It does not bundle dependencies.
The artifact is retained for 14 days. Checksum and recorded CI identity are
available today. Signed GitHub attestations depend on private repository
entitlement.

Publishing is a separate owner action. Obtain authorization, confirm the
exact verified SHA, create or verify an annotated version tag, and publish
the reviewed files and notes in a GitHub Release. Candidate preparation has
read-only repository permissions and performs no deployment.

## Future staging and production contract

Provision and approve the host, domains, monitoring, provider routes, and
staging and production environments before adding deployment jobs. Use
short-lived OIDC credentials where the target supports them, or equivalent
scoped environment credentials. Require explicit promotion approval, pinned
artifact digest, and an independently verified staging run. Confirm available
environment protections before relying on GitHub to enforce approvals.

Review migrations as a separate release operation. Assess table locks and
compatibility with both app and worker versions. Take a PostgreSQL backup,
verify restore readiness, and approve the exact migration plan separately.
Prefer backward-compatible expand/contract changes and defer destructive
cleanup in mixed-version deployments.

Roll the app, worker and dispatcher using the reviewed playbook. Verify HTTP
readiness, PostgreSQL, Redis Security and Broker health, lease recovery, and
outbox progress with synthetic traffic. Promote the same artifact digest to
production after staging verifies it. If rollout fails, restore the previous
compatible app, worker and dispatcher artifact together. Schema reversals or
restores require a separately reviewed recovery decision.
