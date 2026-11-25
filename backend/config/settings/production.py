"""Live infrastructure and security requirements for all production processes."""

from django.core.exceptions import ImproperlyConfigured

from . import base

env = base.load_environment("production")
SECRET_KEY = base.required(env, "SECRET_KEY")
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("Production requires a strong SECRET_KEY.")
if env.bool("DEBUG", default=False):
    raise ImproperlyConfigured("DEBUG must be false outside development.")
DEBUG = False

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
if not ALLOWED_HOSTS or not all(base.explicit_host(host) for host in ALLOWED_HOSTS):
    raise ImproperlyConfigured("Production ALLOWED_HOSTS requires explicit host names.")
CSRF_TRUSTED_ORIGINS = base.csrf_origins(env, https_only=True)

SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = True
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env.bool("TRUST_PROXY_HTTPS_HEADER", default=False)
    else None
)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
if SECURE_HSTS_SECONDS < 0:
    raise ImproperlyConfigured("SECURE_HSTS_SECONDS cannot be negative.")
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

DATABASES = {"default": base.postgres_database(env, production=True)}
if not env.bool("ACCOUNTS_REDIS_SECURITY_ENABLED", default=False):
    raise ImproperlyConfigured("Production requires ACCOUNTS_REDIS_SECURITY_ENABLED=true.")
TESTING = False
PRODUCTION = True

globals().update(base.shared_settings())
globals().update(base.runtime_settings(env, mode="production"))
