import environ
import pytest
from config.redis_clients import configured_redis, parse_redis_endpoint, redis_client
from django.core.exceptions import ImproperlyConfigured
from redis.backoff import NoBackoff
from redis.retry import Retry


def test_logical_databases_do_not_change_redis_endpoint_identity():
    assert parse_redis_endpoint("SECURITY", "redis://localhost:6379/2", production=False) == (
        parse_redis_endpoint("BROKER", "redis://127.0.0.1:6379/14", production=False)
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:6379/0",
        "redis://127.0.0.1:6379/database",
        "redis://198.51.100.1:6379/0",
        "redis://127.0.0.1:6379/0?retry_on_timeout=True",
    ],
)
def test_redis_endpoint_rejects_unsafe_options(url):
    with pytest.raises(ImproperlyConfigured):
        parse_redis_endpoint("SECURITY", url, production=False)


def test_production_endpoint_requires_credentials_and_tls_verification():
    with pytest.raises(ImproperlyConfigured):
        parse_redis_endpoint("SECURITY", "rediss://redis.test/0", production=True)
    assert parse_redis_endpoint(
        "SECURITY",
        "rediss://serviceflow:synthetic@redis.test/0?ssl_cert_reqs=required",
        production=True,
    ) == ("redis.test", 6379)


def test_clients_keep_independent_pools_and_disable_automatic_retries(monkeypatch):
    env = environ.Env()
    monkeypatch.setenv("REDIS_SECURITY_URL", "redis://127.0.0.1:6381/0")
    monkeypatch.setenv("REDIS_CACHE_URL", "redis://127.0.0.1:6382/0")
    security = redis_client(configured_redis(env, "REDIS_SECURITY"))
    cache = redis_client(configured_redis(env, "REDIS_CACHE"))
    assert security.connection_pool is not cache.connection_pool
    assert security.connection_pool.connection_kwargs["retry"] == Retry(NoBackoff(), 0)
    monkeypatch.setenv("REDIS_CACHE_URL", "")
    assert redis_client(configured_redis(env, "REDIS_CACHE")) is None
