# Continuous integration

GitHub Actions runs `ci.yml` for PRs targeting `main`, pushes to `main`,
manual runs and a weekly scheduled run. New commits to an open PR cancel
superseded PR runs. All required lanes run on GitHub-hosted Ubuntu.
The merge gate is the `CI required` job.

| Job | Purpose |
| --- | --- |
| Static and configuration | Install hash-locked dependencies with Python 3.14, run all pre-commit checks (including Ruff), compile/import checks, Django checks, OpenAPI, local links, action pin and workflow validation. |
| Supply chain | Verify runtime, development and CI locks, audit dependencies, scan committed history and the tracked tree with redacted output. |
| Unit | Database-free validation, anonymous API and CSRF, configuration, adapters and rendering. |
| Redis | Disposable Redis processes for OTP Lua, recovery, and Celery UUID-only transport. |
| PostgreSQL | Constraints, rollback, legacy migration import, concurrency, backend auth and migration drift. Committed Booking cases use a separate disposable database in the same job. |
| Security | Committed Accounts workflows, protected CSRF, session and credential actions, OTP and ownership races. |
| Notifications | Encrypted outbox, worker retry and recovery, broker outages, and provider failure boundaries. |
| Frontend | Node 24, locked npm install, npm high and critical audit gate, TypeScript, ESLint, Vitest, and production build. |

Every lane is required. Pytest setup errors, test failures, skipped or xfailed
cases, and empty lanes fail CI. Deselection reflects the lane partition.
Infrastructure errors appear separately in the job summary. Report details
stay in the runner and logs use captured-output suppression. No database or
raw provider artifacts are uploaded by CI.

The static job runs the same all-files hook suite as `make pre-commit`,
independent of whether the contributor installed the local Git hook.
`make test` covers the local Unit and Redis lanes. The merge gate still
requires every hosted lane, frontend verification, and the Supply Chain job. Use the PR template
to report local and hosted results separately.

The shared backend setup selects `SERVICEFLOW_ENV=test` through the existing
`config.settings` entry point. The Unit lane exercises environment selection
and production configuration in fresh processes with synthetic credentials
and blocked network connections. The PostgreSQL-backed lanes continue to
verify their own ephemeral databases and roles.

## Isolation and troubleshooting

Tenant API, lifecycle, and concurrency tests use the existing PostgreSQL
lane. Existing committed fixtures remove only their own rows. The committed Booking lane retains append-only test history within its own disposable database until the infrastructure removes the target. Tenant
delivery tests use fake providers or sealed delivery records and never
send through a production provider. [Tenant operations](tenant-operations.md)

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
  `uv 0.13.10` and the same compile arguments as `scripts/ci/check-locks.sh`.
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

Regenerate `requirements-ci.txt` from the root using pinned `uv 0.13.10`:

```sh
uv pip compile --default-index https://pypi.org/simple --generate-hashes   --python-version "$(cat .python-version)" --only-binary :all:   --no-header --no-annotate --no-strip-extras --group ci -o requirements-ci.txt
```

Verify in a fresh Python 3.14 virtual environment with
`python -m pip --isolated install --require-hashes --only-binary=:all: -r requirements-ci.txt`,
then run `bash scripts/ci/check-locks.sh` and
`python scripts/ci/check-repository.py --audit`. Retain the redacted secret
scan and required CI gate.

## Dependabot update policy

Weekly pip and GitHub Actions checks remain enabled. Version policy excludes
Django `>=5.3.0` while permitting 5.2 LTS patch updates, and excludes
`python-dateutil >=3.0.0`. Celery 5.7.0 requires exactly
`python-dateutil==2.9.0.post0`. Major version-update PRs for only
`actions/checkout` and `actions/setup-python` are ignored. Continue reviewing
compatible action updates and pinning them to full reviewed SHAs. Monitor
Dependabot alerts and review explicit exceptions if a security fix requires
crossing a version boundary. Dependency PRs require the same CI and review
as other changes.

## Repository controls and maintainer checks

Use **Settings → Actions → General** to verify read-only default workflow
permissions, disable Actions approval of PRs, and restrict allowed actions
where supported. Review the dependency graph, Dependabot settings and
security scanning features under the repository's Security settings.
In-tree scanning does not require GitHub Advanced Security.

Keep the repository private. Automatic deletion of merged head branches is
set under **Settings → General → Pull Requests**. The maintainer checks the
latest PR revision against current `main`, requires the successful
`CI required` check and resolves review conversations before merging through
GitHub. GitHub currently restricts rulesets and classic branch protection on
this private repository's plan, so the maintainer enforces this procedure.

If the repository becomes eligible, go to **Settings → Rules → Rulesets →
New ruleset → New branch ruleset**. Target `main` and select **Active**.
Require a pull request before merging and require conversation resolution.
Leave required approval count at zero while there is a sole maintainer.
Require the `CI required` check from GitHub Actions and require branches to
be up to date before merging. Enable **Block force pushes** and **Restrict
deletions**. Verify the maintainer's administrative recovery access before
saving. CODEOWNERS routes reviews and does not configure enforcement.

## Delivery and deployment

Use the separate [release candidate workflow](release.md) after a successful
push CI run. It produces a source candidate and provenance metadata.
Production deployment requires a separate infrastructure and approval design.

Backend CI compiles the Persian catalog with GNU gettext. The static job checks
the source inventory, placeholders, and generated frontend API message
registry. The frontend job checks locale keys and interpolation before
building the SPA and packaging font assets.

The PostgreSQL job runs committed Wallets races and restricted runtime-role
checks on its own disposable `serviceflow_test_wallets` target. See the
[Wallet operations runbook](wallet-operations.md).

The PostgreSQL job includes a dedicated committed Payments lane on `serviceflow_test_payments`.

The PostgreSQL job also provisions a separate disposable `serviceflow_test_tickets` database for committed submission, review, and media races. The required job count is unchanged. See [Ticket operations](ticket-operations.md).

See [ticket conversations](../architecture/ticket-conversations.md) and [reporting and authorization](../architecture/reports.md) for the corresponding API, localization, and verification contracts.


The Backoffice authorization tests use the isolated PostgreSQL and Security
fixtures. Its committed assignment, support-context, and owner replay races
use the dedicated Tickets database and independent connections. Owner
authenticator tests use synthetic factors without enabling a durable owner.
