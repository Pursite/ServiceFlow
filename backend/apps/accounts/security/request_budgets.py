"""Shared Redis Security connection, with budgets separate from authentication."""

from config.redis_clients import redis_client
from django.conf import settings
from redis.exceptions import RedisError

from apps.accounts.security.repository import RateLimited, SecurityUnavailable
from apps.accounts.services.authentication import digest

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
        redis.call('SET', key, 1, 'PX', ARGV[#KEYS + 1])
    else
        redis.call('SET', key, counters[index] + 1, 'KEEPTTL')
    end
end
return 0
"""


def consume(request, *, namespace, operation, limits, window=60, subject=None):
    # Use the trusted immediate address. Forwarded client information belongs at ingress.
    client = (
        redis_client(settings.REDIS_SECURITY) if settings.ACCOUNTS_REDIS_SECURITY_ENABLED else None
    )
    if client is None:
        raise SecurityUnavailable()
    prefix = f"serviceflow:security:v1:{namespace}:v1:{operation}"
    actor = digest(f"{namespace}-actor", request.user.pk if subject is None else subject)
    address = digest(f"{namespace}-address", request.META.get("REMOTE_ADDR") or "unknown")
    try:
        retry_ms = client.register_script(CONSUME)(
            keys=[f"{prefix}:actor:{actor}", f"{prefix}:address:{address}", f"{prefix}:global"],
            args=[*limits, window * 1000],
        )
    except RedisError:
        raise SecurityUnavailable() from None
    if retry_ms < 0:
        raise SecurityUnavailable()
    if retry_ms:
        raise RateLimited((retry_ms + 999) // 1_000)
