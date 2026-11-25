"""Isolated test credentials, providers, and opt-in Redis and eager execution."""

from django.core.exceptions import ImproperlyConfigured

from . import base

env = base.load_environment("test")
SECRET_KEY = base.required(env, "SECRET_KEY")
if env.bool("DEBUG", default=False):
    raise ImproperlyConfigured("DEBUG must be false outside development.")
DEBUG = False
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = base.csrf_origins(env)
DATABASES = {"default": base.postgres_database(env, testing=True)}

SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = False
SECURE_PROXY_SSL_HEADER = None
SECURE_HSTS_SECONDS = 0
TESTING = True
PRODUCTION = False

globals().update(base.shared_settings())
globals().update(base.runtime_settings(env, mode="test"))
