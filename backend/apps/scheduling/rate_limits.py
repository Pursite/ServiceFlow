"""Scheduling's existing request budgets and error contract."""

from apps.accounts.security.repository import RateLimited
from apps.accounts.security.request_budgets import consume
from apps.tenants.services import fail


def require_budget(request, operation):
    limits = (30, 240, 1_200) if operation == "availability" else (30, 180, 600)
    require_budget_for(request, namespace="scheduling", operation=operation, limits=limits)


def require_budget_for(request, *, namespace, operation, limits):
    try:
        consume(request, namespace=namespace, operation=operation, limits=limits)
    except RateLimited as error:
        fail("rate_limited", 429, retry_after=error.retry_after)
