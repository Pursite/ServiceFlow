from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from apps.accounts.security import request_budgets
from apps.accounts.security.repository import SecurityUnavailable
from apps.scheduling import rate_limits
from apps.tenants.services import TenantError
from django.test import RequestFactory


def test_scheduling_budget_fails_closed_when_security_is_disabled(settings):
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = False
    with pytest.raises(SecurityUnavailable):
        rate_limits.require_budget(RequestFactory().post("/"), "availability")


@pytest.mark.redis
def test_shared_redis_acl_enforces_independent_atomic_budgets(
    isolated_redis, monkeypatch, settings
):
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = True
    settings.RATE_LIMIT_HMAC_KEY = b"x" * 32
    request = RequestFactory().post("/")
    request.user = SimpleNamespace(pk=17)

    def admit(_):
        try:
            rate_limits.require_budget(request, "availability")
        except TenantError as error:
            assert error.code == "rate_limited"
            assert 0 < error.retry_after <= 60
            return False
        return True

    with isolated_redis("security") as repository:
        monkeypatch.setattr(request_budgets, "redis_client", lambda endpoint: repository.client)
        with ThreadPoolExecutor(max_workers=8) as executor:
            assert sum(executor.map(admit, range(40))) == 30
        rate_limits.require_budget(request, "mutation")
        request.user = SimpleNamespace(pk=18)
        assert admit(None)
