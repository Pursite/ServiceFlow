"""Shared Redis Security connection, with budgets separate from authentication."""

from config.redis_clients import redis_client
from django.conf import settings
from redis.exceptions import RedisError

from apps.accounts.security.repository import SecurityUnavailable
from apps.accounts.services.authentication import digest
from apps.tenants.services import fail

# Check and consume all dimensions atomically. TTL bounds state and supplies Retry-After.
CONSUME = """
local retry = 0
local counters = {}
for index, key in ipairs(KEYS) do
    local current = redis.call('GET', key)
    local count = tonumber(current or '0')
    if not count then return -1 end
    counters[index] = count
    if current then
        local ttl = redis.call('PTTL', key)
        if ttl <= 0 then return -1 end
        if count >= tonumber(ARGV[index]) then retry = math.max(retry, ttl) end
    end
end
if retry > 0 then return retry end
for index, key in ipairs(KEYS) do
    if counters[index] == 0 then
        redis.call('SET', key, 1, 'PX', 60000)
    else
        redis.call('SET', key, counters[index] + 1, 'KEEPTTL')
    end
end
return 0
"""


def require_budget(request, operation):
    limits = (30, 240, 1_200) if operation == "availability" else (30, 180, 600)
    require_budget_for(request, namespace="scheduling", operation=operation, limits=limits)


def require_budget_for(request, *, namespace, operation, limits):
    # Use the trusted immediate address. Forwarded client information belongs at ingress.
    client = (
        redis_client(settings.REDIS_SECURITY) if settings.ACCOUNTS_REDIS_SECURITY_ENABLED else None
    )
    if client is None:
        raise SecurityUnavailable()
    prefix = f"serviceflow:security:v1:{namespace}:v1:{operation}"
    actor = digest(f"{namespace}-actor", request.user.pk)
    address = digest(f"{namespace}-address", request.META.get("REMOTE_ADDR") or "unknown")
    try:
        retry_ms = client.register_script(CONSUME)(
            keys=[f"{prefix}:actor:{actor}", f"{prefix}:address:{address}", f"{prefix}:global"],
            args=limits,
        )
    except RedisError:
        raise SecurityUnavailable() from None
    if retry_ms < 0:
        raise SecurityUnavailable()
    if retry_ms:
        fail("rate_limited", 429, retry_after=(retry_ms + 999) // 1_000)
