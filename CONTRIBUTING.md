# Contributing

Set up Python 3.14, a virtual environment, and native PostgreSQL and Redis on
Ubuntu. Follow the [development guide](docs/engineering/development.md) for
test targets and the [CI guide](docs/engineering/ci-cd.md) for required checks.

Use a focused branch such as `feat/short-description`, `fix/short-description`,
`docs/short-description`, or `chore/short-description`. Use Conventional
Commits such as `fix(accounts): preserve authorization on resend`.

Before opening a PR against `main`:

1. Run Ruff lint and formatting checks, Django system checks, and the relevant
   isolated tests. Report blocked lanes explicitly.
2. Explain the change and add tests for changed behavior. Update API,
   architecture, and environment documentation where the behavior changed.
3. Obtain migration review before schema changes. Preserve historical migrations
   and use the owner-approved migration procedure for developer databases.
4. Keep credentials and customer data outside commits and test
   fixtures. Follow the [security policy](SECURITY.md) for vulnerabilities.

Use GitHub Issues for ordinary bugs with sanitized context, reproduction
steps, and expected behavior. The maintainer reviews scope, the latest PR
revision, and the `CI required` result before merging through GitHub.
Workflow, authentication, notification-security and migration changes require
explicit maintainer review.
