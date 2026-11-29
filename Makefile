.DEFAULT_GOAL := help

VENV ?= .venv
VENV_BIN := $(abspath $(VENV))/bin
PYTHON := $(VENV_BIN)/python
MANAGE := "$(PYTHON)" backend/manage.py

.PHONY: help check lint format-check format test-unit test-redis test schema-check migrate-plan run worker dispatcher pre-commit localization-build localization-check

help: ## List commands (run from the repository root).
	@awk -F ':.*## ' '/^[a-z][a-z-]*:.*## / { printf "  %-15s %s\n", $$1, $$2 }' Makefile

check: lint format-check schema-check localization-check ## Run static, Django, OpenAPI and repository checks.
	$(MANAGE) check
	"$(PYTHON)" scripts/ci/check-repository.py

lint: ## Lint with Ruff without applying fixes.
	"$(PYTHON)" -m ruff check --no-fix .

format-check: ## Check Ruff formatting without editing files.
	"$(PYTHON)" -m ruff format --check .

format: ## Apply Ruff formatting.
	"$(PYTHON)" -m ruff format .

test-unit: ## Run the database-free CI unit lane locally.
	SERVICEFLOW_ENV=test "$(PYTHON)" scripts/ci/run-tests.py unit

test-redis: ## Run the CI Redis lane using disposable Redis processes.
	SERVICEFLOW_ENV=test "$(PYTHON)" scripts/ci/run-tests.py redis

test: test-unit test-redis ## Run both local lanes. PostgreSQL needs approved test targets.

schema-check: ## Generate and validate OpenAPI without writing a schema file.
	$(MANAGE) spectacular --validate --fail-on-warn >/dev/null

localization-build: ## Compile the Persian Django catalog.
	msgfmt --check -o backend/locale/fa/LC_MESSAGES/django.mo backend/locale/fa/LC_MESSAGES/django.po

localization-check: ## Verify backend gettext and generated frontend API resources.
	"$(PYTHON)" scripts/ci/check-localizations.py

migrate-plan: ## Show the database migration plan without applying it.
	$(MANAGE) migrate --plan

run: ## Start Django on 127.0.0.1:8001.
	$(MANAGE) runserver 127.0.0.1:8001

worker: ## Start the Celery Notifications worker.
	PYTHONPATH=backend "$(PYTHON)" -m celery -A config.celery:app worker -Q notifications --loglevel WARNING

dispatcher: ## Start the Notifications outbox dispatcher.
	$(MANAGE) dispatch_notifications

pre-commit: ## Run all hooks against tracked files.
	PATH="$(VENV_BIN):$$PATH" "$(PYTHON)" -m pre_commit run --all-files
