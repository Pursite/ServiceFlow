import base64
import binascii
import json
import os
import re
import ssl
from pathlib import Path
from urllib.parse import urlsplit

import environ
from apps.notifications.provider_settings import load_email_settings, load_sms_settings
from apps.notifications.tasks import QUEUE as NOTIFICATION_QUEUE
from apps.notifications.tasks import TASK_NAME as NOTIFICATION_TASK
from django.core.exceptions import ImproperlyConfigured

from .local_env import read_local_env
from .redis_clients import configured_redis, parse_redis_endpoint

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent
mode = os.environ.get("SERVICEFLOW_ENV", "development")
if mode not in {"development", "test", "production"}:
    raise ImproperlyConfigured("SERVICEFLOW_ENV must be development, test, or production.")
TESTING = mode == "test"
PRODUCTION = mode == "production"

if not PRODUCTION:
    local_env = read_local_env(PROJECT_ROOT / ".env")
    if not TESTING and local_env.get("SERVICEFLOW_ENV", mode) != mode:
        raise ImproperlyConfigured(
            "Set non-development SERVICEFLOW_ENV in the process environment."
        )
    for name, value in local_env.items():
        if not TESTING or name == "SECRET_KEY" or name.startswith("TEST_DB_"):
            os.environ.setdefault(name, value)
env = environ.Env()

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def required(name):
    value = env.str(name, default="")
    if not value.strip():
        raise ImproperlyConfigured(f"{name} is required.")
    return value


def decode_key(value, setting_name):
    try:
        key = base64.b64decode(value, altchars=b"-_", validate=True)

    except (
        ValueError,
        TypeError,
        binascii.Error,
    ):
        key = b""
    if len(key) != 32:
        raise ImproperlyConfigured(f"{setting_name} requires base64-encoded 32-byte keys.")
    return key


def keyring(name, active_name, *, require_in_production=True):
    raw = required(name) if PRODUCTION and require_in_production else env.str(name, default="")
    active_id = env.str(active_name, default="")
    if not raw and not active_id:
        return {}, ""
    try:
        keys = json.loads(raw)
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be a JSON object.") from None
    if not isinstance(keys, dict) or not keys or active_id not in keys:
        raise ImproperlyConfigured(f"{name} must contain the active key selected by {active_name}.")
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", key_id) for key_id in keys):
        raise ImproperlyConfigured(f"{name} contains an invalid key ID.")
    return {key_id: decode_key(value, name) for key_id, value in keys.items()}, active_id


SECRET_KEY = required("SECRET_KEY")
DEBUG = env.bool("DEBUG", default=False)
if (PRODUCTION or TESTING) and DEBUG:
    raise ImproperlyConfigured("DEBUG must be false outside development.")
if PRODUCTION and (
    len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-")
):
    raise ImproperlyConfigured("Production requires a strong SECRET_KEY.")

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[] if PRODUCTION else ["localhost", "127.0.0.1"])
if PRODUCTION and (
    not ALLOWED_HOSTS
    or any(not host or host.startswith(".") or "*" in host for host in ALLOWED_HOSTS)
):
    raise ImproperlyConfigured("Production ALLOWED_HOSTS requires explicit host names.")
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
for origin in CSRF_TRUSTED_ORIGINS:
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in ({"https"} if PRODUCTION else {"http", "https"})
        or not parsed.hostname
        or "*" in parsed.netloc
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ImproperlyConfigured("CSRF_TRUSTED_ORIGINS requires explicit origins.")

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_SECURE = PRODUCTION
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_SECURE = PRODUCTION
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_SSL_REDIRECT = PRODUCTION
SECURE_PROXY_SSL_HEADER = None
if PRODUCTION and env.bool("TRUST_PROXY_HTTPS_HEADER", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0) if PRODUCTION else 0
if SECURE_HSTS_SECONDS < 0:
    raise ImproperlyConfigured("SECURE_HSTS_SECONDS cannot be negative.")
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.accounts.apps.AccountsConfig",
    "apps.notifications.apps.NotificationsConfig",
]
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["apps.accounts.auth_backends.AccountsBackend"]
CSRF_FAILURE_VIEW = "apps.accounts.api.exceptions.csrf_failure"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

db_prefix = "TEST_DB_" if TESTING else "DB_"
db_name = required(f"{db_prefix}NAME")
db_user = required(f"{db_prefix}USER")
db_host = required(f"{db_prefix}HOST")
if TESTING and not re.fullmatch(r"serviceflow_test(?:_[a-z0-9_]+)?", db_name):
    raise ImproperlyConfigured("TEST_DB_NAME must identify a dedicated ServiceFlow test database.")
if TESTING and db_user != db_name:
    raise ImproperlyConfigured("TEST_DB_USER must match the dedicated ServiceFlow test database.")
if not PRODUCTION and db_host not in LOOPBACK_HOSTS:
    raise ImproperlyConfigured("Local PostgreSQL settings require a loopback host.")
sslmode = env.str("DB_SSLMODE", default="verify-full" if PRODUCTION else "disable")
if PRODUCTION and sslmode != "verify-full":
    raise ImproperlyConfigured("Production DB_SSLMODE must be verify-full.")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": db_name,
        "USER": db_user,
        "PASSWORD": required(f"{db_prefix}PASSWORD"),
        "HOST": db_host,
        "PORT": env.int(f"{db_prefix}PORT", default=5432),
        "OPTIONS": {"sslmode": sslmode, "connect_timeout": 5},
    }
}
if TESTING:
    DATABASES["default"]["TEST"] = {"NAME": db_name}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 15},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

OTP_HMAC_KEYS, OTP_HMAC_ACTIVE_KEY_ID = keyring("OTP_HMAC_KEYS", "OTP_HMAC_ACTIVE_KEY_ID")
AUTH_DELIVERY_KEYS, AUTH_DELIVERY_ACTIVE_KEY_ID = keyring(
    "AUTH_DELIVERY_KEYS", "AUTH_DELIVERY_ACTIVE_KEY_ID"
)
NOTIFICATIONS_DEDUPE_KEYS, NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = keyring(
    "NOTIFICATIONS_DEDUPE_KEYS", "NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID", require_in_production=False
)
NOTIFICATIONS_DISPATCH_ENABLED = env.bool("NOTIFICATIONS_DISPATCH_ENABLED", default=False)

rate_limit_key = (
    required("RATE_LIMIT_HMAC_KEY") if PRODUCTION else env.str("RATE_LIMIT_HMAC_KEY", default="")
)
RATE_LIMIT_HMAC_KEY = decode_key(rate_limit_key, "RATE_LIMIT_HMAC_KEY") if rate_limit_key else None
phone_index_key = env.str("PHONE_OWNERSHIP_HMAC_KEY", default="")
PHONE_OWNERSHIP_HMAC_KEY = (
    decode_key(phone_index_key, "PHONE_OWNERSHIP_HMAC_KEY") if phone_index_key else None
)
if PHONE_OWNERSHIP_HMAC_KEY is not None and PHONE_OWNERSHIP_HMAC_KEY in {
    *OTP_HMAC_KEYS.values(),
    *AUTH_DELIVERY_KEYS.values(),
    RATE_LIMIT_HMAC_KEY,
}:
    raise ImproperlyConfigured("The phone ownership key must be distinct.")
if set(OTP_HMAC_KEYS.values()) & set(AUTH_DELIVERY_KEYS.values()) or RATE_LIMIT_HMAC_KEY in {
    *OTP_HMAC_KEYS.values(),
    *AUTH_DELIVERY_KEYS.values(),
}:
    raise ImproperlyConfigured("OTP, delivery, and rate-limit keys must be distinct.")

if set(NOTIFICATIONS_DEDUPE_KEYS.values()) & {
    *OTP_HMAC_KEYS.values(),
    *AUTH_DELIVERY_KEYS.values(),
    RATE_LIMIT_HMAC_KEY,
    PHONE_OWNERSHIP_HMAC_KEY,
}:
    raise ImproperlyConfigured(
        "Notification dedupe keys must be distinct from other security keys."
    )

email = load_email_settings(env, mode=mode, project_root=PROJECT_ROOT)
EMAIL_ENABLED = email.enabled
EMAIL_BACKEND = email.backend
EMAIL_FILE_PATH = email.file_path
EMAIL_HOST = email.host
EMAIL_PORT = email.port
EMAIL_HOST_USER = email.username
EMAIL_HOST_PASSWORD = email.password
EMAIL_USE_TLS = email.use_tls
EMAIL_USE_SSL = email.use_ssl
EMAIL_TIMEOUT = email.timeout
DEFAULT_FROM_EMAIL = email.from_address

SMS = load_sms_settings(env, mode=mode)
SMS_ENABLED = SMS.enabled
SMS_PROVIDER = SMS.provider
SMS_API_KEY = SMS.api_key
SMS_API_SECRET = SMS.api_secret
SMS_SENDER_ID = SMS.sender_id
SMS_API_BASE_URL = SMS.api_base_url
SMS_TIMEOUT_SECONDS = SMS.timeout

CELERY_BROKER_URL = env.str(
    "CELERY_BROKER_URL",
    default="" if PRODUCTION or TESTING else "redis://127.0.0.1:6379/14",
)
REDIS_SECURITY = configured_redis(
    env,
    "REDIS_SECURITY",
    default_url="" if PRODUCTION or TESTING else "redis://127.0.0.1:6381/0",
    production=PRODUCTION,
)
REDIS_CACHE = configured_redis(env, "REDIS_CACHE", production=PRODUCTION)
redis_endpoints = [
    parse_redis_endpoint(name, url, production=PRODUCTION)
    for name, url in (
        ("CELERY_BROKER_URL", CELERY_BROKER_URL),
        ("REDIS_SECURITY_URL", REDIS_SECURITY.url),
        ("REDIS_CACHE_URL", REDIS_CACHE.url),
    )
    if url
]
if len(set(redis_endpoints)) != len(redis_endpoints):
    raise ImproperlyConfigured("Security, cache, and broker require separate Redis endpoints.")
if not TESTING and not CELERY_BROKER_URL:
    raise ImproperlyConfigured("CELERY_BROKER_URL is required outside tests.")
if CELERY_BROKER_URL.startswith("rediss:"):
    CELERY_BROKER_USE_SSL = {"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_check_hostname": True}
ACCOUNTS_REDIS_SECURITY_ENABLED = env.bool("ACCOUNTS_REDIS_SECURITY_ENABLED", default=False)
if ACCOUNTS_REDIS_SECURITY_ENABLED and not (
    REDIS_SECURITY.url
    and OTP_HMAC_KEYS
    and AUTH_DELIVERY_KEYS
    and RATE_LIMIT_HMAC_KEY
    and PHONE_OWNERSHIP_HMAC_KEY
):
    raise ImproperlyConfigured("Accounts Security requires an endpoint and all security keys.")

CELERY_BROKER_CONNECTION_TIMEOUT = env.float("CELERY_BROKER_CONNECT_TIMEOUT", default=5)
broker_socket_timeout = env.float("CELERY_BROKER_SOCKET_TIMEOUT", default=5)
if not (0 < CELERY_BROKER_CONNECTION_TIMEOUT <= 30 and 0 < broker_socket_timeout <= 30):
    raise ImproperlyConfigured("Celery broker timeouts are out of range.")
eager = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
eager_propagates = env.bool("CELERY_TASK_EAGER_PROPAGATES", default=False)
if not TESTING and (eager or eager_propagates):
    raise ImproperlyConfigured("Celery eager mode is available only in tests.")
CELERY_TASK_ALWAYS_EAGER = eager
CELERY_TASK_EAGER_PROPAGATES = eager_propagates
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_TASK_ROUTES = {NOTIFICATION_TASK: {"queue": NOTIFICATION_QUEUE}}
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_SOFT_TIME_LIMIT = 12
CELERY_TASK_TIME_LIMIT = 15
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "visibility_timeout": 60,
    "socket_connect_timeout": CELERY_BROKER_CONNECTION_TIMEOUT,
    "socket_timeout": broker_socket_timeout,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"metadata": {"()": "config.logging.MetadataFormatter"}},
    "handlers": {"stderr": {"class": "logging.StreamHandler", "formatter": "metadata"}},
    "root": {"handlers": ["stderr"], "level": "WARNING"},
    "loggers": {
        "django": {"handlers": ["stderr"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["stderr"], "level": "WARNING", "propagate": False},
    },
}
