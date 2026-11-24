# Continuous integration

GitHub Actions runs `ci.yml` for PRs targeting `main`, pushes to `main`,
manual runs and a weekly scheduled run. New commits to an open PR cancel
superseded PR runs. All required lanes run on GitHub-hosted Ubuntu.
The merge gate is the `CI required` job.

| Job | Purpose |
| --- | --- |
| Static and configuration | Install hash-locked dependencies with Python 3.14, run Ruff, compile/import checks, Django checks, OpenAPI, local links, action pin and workflow validation. |
| Supply chain | Verify both application locks, audit dependencies, scan committed history and the tracked tree with redacted output. |
| Unit | Database-free validation, anonymous API and CSRF, configuration, adapters and rendering. |
| Redis | Disposable Redis processes for OTP Lua, recovery, and Celery UUID-only transport. |
| PostgreSQL | Constraints, rollback, legacy migration import, concurrency, backend auth and migration drift. |
| Security | Committed Accounts workflows, protected CSRF, session and credential actions, OTP and ownership races. |
| Notifications | Encrypted outbox, worker retry and recovery, broker outages, and provider failure boundaries. |

Every lane is required. Pytest setup errors, test failures, skipped or xfailed
cases, and empty lanes fail CI. Deselection reflects the lane partition.
Infrastructure errors appear separately in the job summary. Report details
stay in the runner and logs use captured-output suppression. No database or
raw provider artifacts are uploaded by CI.

## Isolation and troubleshooting

Each PostgreSQL lane starts a fresh PostgreSQL 16 container pinned by digest
inside the hosted runner. It generates per-job credentials, uses a random
loopback host port, and verifies role, owner, major version, and connection
denial to a development-named sentinel before migrations run. The regular
pytest harness checks the schema again and runs against the limited test
role. CI cleans up its job-owned container. Native local development
continues to use the [developer workflow](development.md).

- A PostgreSQL setup failure means subsequent integration tests did not run.
  Check the service digest, connection identity, role permissions and schema.
- A Redis failure may mean the binary or Unix socket is unavailable. Check the
  relevant fixture output. Security and Broker use separate processes where
  the test exercises both workloads.
- Hash or dependency drift requires a reviewed lock update. From the root use
  `uv 0.13.9` and the same compile arguments as `scripts/ci/check-locks.sh`.
  Copy both existing requirements files as the resolver baseline and resolve
  runtime first, then development with the runtime file as its constraint.
  Review the dependency diff and perform a clean binary-only installation.
- Scanner outages block CI. Review advisories by identifier and version before
  changing pins. Approved, time-limited exceptions belong in
  [security-exceptions.toml](security-exceptions.toml). Expired entries fail.
  Dependabot raises weekly updates. Review action SHAs at the upstream
  repository and rerun CI for any action or dependency update.
- Treat a secret result as confidential. Investigate without copying values to
  issues, logs, or artifacts. Rotate real exposures and coordinate any history
  remediation with the owner. Only narrow reviewed synthetic matches may be
  suppressed by a future explicit policy change.

## Supply Chain environment

The [first main CI run](https://github.com/Pursite/ServiceFlow/actions/runs/45452697398)
reached `check-repository.py` but failed importing `yaml`. The development
environment installed PyYAML transitively, while the independent Supply Chain
environment installed only the CI lock. The `ci` dependency group now
declares PyYAML explicitly. `check-locks.sh` verifies all three locks.

Regenerate `requirements-ci.txt` from the root using pinned `uv 0.13.9`:

```sh
uv pip compile --default-index https://pypi.org/simple --generate-hashes   --python-version "$(cat .python-version)" --only-binary :all:   --no-header --no-annotate --no-strip-extras --group ci -o requirements-ci.txt
```

Verify in a fresh Python 3.14 virtual environment with
`python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements-ci.txt`,
then run `bash scripts/ci/check-locks.sh` and
`python scripts/ci/check-repository.py --audit`. Retain the redacted secret
scan and required CI gate.

Dependabot PRs #5, #6, and #8 exhibited the shared missing-import failure.
PR #7 is independent: `python-dateutil` 4.0.0 conflicts with Celery 5.7.0's
exact 2.9.0.post0 constraint. Django updates remain on the selected 5.2 LTS
line for this checkpoint. Require a successful hosted PR run with all five
test lanes and Supply Chain before recommending merge.

## Repository controls and maintainer checks

Use **Settings → Actions → General** to verify read-only default workflow
permissions, disable Actions approval of PRs, and restrict allowed actions
where supported. Review the dependency graph, Dependabot settings and
security scanning features under the repository's Security settings.
In-tree scanning does not require GitHub Advanced Security.

Keep the repository private. The maintainer checks the latest PR revision,
records review, requires successful checks, and merges through GitHub. Under
the current repository plan this is an owner procedure. There is no active
ruleset enforcement. If eligible, create a main-targeted branch ruleset
under **Settings → Rules → Rulesets** and require PRs and the observed
`CI required` check from GitHub Actions. Block force pushes and deletions.
Require independent review after appointing another reviewer. Verify the
maintainer's administrative recovery access before enabling enforcement.
CODEOWNERS routes reviews and does not configure rulesets.

## Delivery and deployment

Use the separate [release candidate workflow](release.md) after a successful
push CI run. It produces a source candidate and provenance metadata.
Production deployment requires a separate infrastructure and approval design.
