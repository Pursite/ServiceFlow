from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import ImproperlyConfigured
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def parse_redis_endpoint(name, url, *, production):
    if ";" in url or any(character.isspace() for character in url):
        raise ImproperlyConfigured(f"{name} must be a single Redis URL with escaped credentials.")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be a valid Redis URL.") from None
    if (
        parsed.scheme not in {"redis", "rediss"}
        or not parsed.hostname
        or parsed.fragment
        or (parsed.path and not parsed.path.removeprefix("/").isdigit())
    ):
        raise ImproperlyConfigured(f"{name} must be a Redis URL with a numeric database.")
    if not production and parsed.hostname not in LOOPBACK_HOSTS:
        raise ImproperlyConfigured(f"{name} must use a loopback address.")
    options = parse_qs(parsed.query, keep_blank_values=True)
    verify_ca = {"ssl_cert_reqs": ["required"]}
    verify_host = {**verify_ca, "ssl_check_hostname": ["true"]}
    if options and (parsed.scheme != "rediss" or options not in (verify_ca, verify_host)):
        raise ImproperlyConfigured(f"{name} contains unsupported connection options.")
    if production and (parsed.scheme != "rediss" or not parsed.password or not options):
        raise ImproperlyConfigured(f"{name} requires authenticated Redis with verified TLS.")
    # Celery reads the process URL directly, and Kombu uses its query options over broker_use_ssl.
    if name == "CELERY_BROKER_URL" and options == verify_ca:
        raise ImproperlyConfigured(
            "CELERY_BROKER_URL requires ssl_check_hostname=true for TLS options."
        )
    host = "loopback" if parsed.hostname in LOOPBACK_HOSTS else parsed.hostname
    return host, port or 6379


@dataclass(frozen=True)
class RedisEndpoint:
    url: str = field(repr=False)
    connect_timeout: float
    socket_timeout: float
    max_connections: int


def configured_redis(env, name, *, default_url="", production=False):
    url = env.str(f"{name}_URL", default=default_url)
    if url:
        parse_redis_endpoint(f"{name}_URL", url, production=production)
    connect_timeout = env.float(f"{name}_CONNECT_TIMEOUT", default=0.25)
    socket_timeout = env.float(f"{name}_SOCKET_TIMEOUT", default=0.25)
    max_connections = env.int(f"{name}_MAX_CONNECTIONS", default=16)
    if not (0 < connect_timeout <= 5 and 0 < socket_timeout <= 5 and 1 <= max_connections <= 128):
        raise ImproperlyConfigured(f"{name} has invalid connection limits.")
    return RedisEndpoint(url, connect_timeout, socket_timeout, max_connections)


@lru_cache(maxsize=8)
def redis_client(endpoint):
    if not endpoint.url:
        return None
    ssl_options = {"ssl_check_hostname": True} if endpoint.url.startswith("rediss:") else {}
    return Redis.from_url(
        endpoint.url,
        socket_connect_timeout=endpoint.connect_timeout,
        socket_timeout=endpoint.socket_timeout,
        max_connections=endpoint.max_connections,
        decode_responses=True,
        # In particular, never retry a timed-out OTP consume or permit acquisition.
        retry=Retry(NoBackoff(), 0),
        **ssl_options,
    )
