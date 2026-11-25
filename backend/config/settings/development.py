"""Native development services and safe local delivery defaults."""

from . import base

env = base.load_environment("development")
SECRET_KEY = base.required(env, "SECRET_KEY")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = base.csrf_origins(env)
DATABASES = {"default": base.postgres_database(env)}

SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = False
SECURE_PROXY_SSL_HEADER = None
SECURE_HSTS_SECONDS = 0
TESTING = PRODUCTION = False

globals().update(base.shared_settings())
globals().update(
    base.runtime_settings(
        env,
        mode="development",
        broker_default="redis://127.0.0.1:6379/14",
        security_default="redis://127.0.0.1:6381/0",
    )
)
