"""Shared Django settings and configuration validation."""

import base64
import json
import os
import re
import ssl
from ipaddress import IPv6Address
from pathlib import Path
from urllib.parse import urlsplit

import environ
from apps.notifications.provider_settings import (
    load_email_settings,
    load_provider_registry,
    load_sms_settings,
)
from apps.notifications.tasks import QUEUE as NOTIFICATION_QUEUE
from apps.notifications.tasks import TASK_NAME as NOTIFICATION_TASK
from apps.payments.configuration import load as load_payments
from django.core.exceptions import ImproperlyConfigured

from config.local_env import read_local_env
from config.redis_clients import LOOPBACK_HOSTS, configured_redis, parse_redis_endpoint

BASE_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BASE_DIR.parent

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

INSTALLED_APPS = [
    "apps.accounts.apps.SiteOwnerAdminConfig",
    # Earlier apps override management commands registered by later apps.
    "apps.accounts.apps.AccountsConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.postgres",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.catalog.apps.CatalogConfig",
    "apps.locations.apps.LocationsConfig",
    "apps.notifications.apps.NotificationsConfig",
    "apps.tenants.apps.TenantsConfig",
    "apps.scheduling.apps.SchedulingConfig",
    "apps.bookings.apps.BookingsConfig",
    "apps.wallets.apps.WalletsConfig",
    "apps.payments",
    "apps.tickets.apps.TicketsConfig",
    "apps.reports",
    "apps.backoffice",
]
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["apps.accounts.auth_backends.AccountsBackend"]
CSRF_FAILURE_VIEW = "config.views.csrf_failure"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.localization.ApplicationLocaleMiddleware",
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
        "DIRS": [BASE_DIR / "templates"],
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

LANGUAGE_CODE = "fa"
LANGUAGES = [("fa", "Persian"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
LANGUAGE_COOKIE_NAME = "serviceflow_language"
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60
LANGUAGE_COOKIE_SAMESITE = "Lax"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_TASK_ROUTES = {NOTIFICATION_TASK: {"queue": NOTIFICATION_QUEUE}}
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_SOFT_TIME_LIMIT = 12
CELERY_TASK_TIME_LIMIT = 15
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
SPECTACULAR_SETTINGS = {
    "ENUM_NAME_OVERRIDES": {
        "PasswordReauthPurpose": ["change_phone"],
        "SupportGrantStatus": ["ACTIVE", "DISABLED", "REVOKED"],
        "TicketStatus": ["OPEN", "IN_REVIEW", "CLOSED"],
        "PhoneReauthPurpose": ["change_phone", "set_password"],
        "BookingState": ["HELD", "CONFIRMED", "EXPIRED", "CANCELLED"],
        "BookingChangeState": [
            "PENDING",
            "ACCEPTED",
            "REJECTED",
            "WITHDRAWN",
            "EXPIRED",
            "SUPERSEDED",
        ],
        "PaymentMethod": ["WALLET", "GATEWAY"],
        "SchedulingWindowMode": ["ROLLING", "FIXED"],
    },
}

CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "metadata": {"()": "config.logging.MetadataFormatter"},
        "scheduling": {"()": "config.logging.SchedulingFormatter"},
    },
    "handlers": {
        "stderr": {"class": "logging.StreamHandler", "formatter": "metadata"},
        "scheduling": {"class": "logging.StreamHandler", "formatter": "scheduling"},
    },
    "root": {"handlers": ["stderr"], "level": "WARNING"},
    "loggers": {
        "serviceflow.scheduling.requests": {
            "handlers": ["scheduling"],
            "level": "INFO",
            "propagate": False,
        },
        "django": {"handlers": ["stderr"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["stderr"], "level": "WARNING", "propagate": False},
    },
}


def shared_settings():
    return {name: value for name, value in globals().items() if name.isupper()}


def selected_environment():
    mode = os.environ.get("SERVICEFLOW_ENV", "development")
    if mode not in {"development", "test", "production"}:
        raise ImproperlyConfigured("SERVICEFLOW_ENV must be development, test, or production.")
    return mode


class _Environment(environ.Env):
    def get_value(self, var, *args, **kwargs):
        try:
            return super().get_value(var, *args, **kwargs)
        except ValueError, TypeError:
            raise ImproperlyConfigured(f"{var} has an invalid value.") from None


def load_environment(mode):
    if selected_environment() != mode:
        raise ImproperlyConfigured(f"config.settings.{mode} requires SERVICEFLOW_ENV={mode}.")

    values = dict(os.environ)
    if mode != "production":
        local = read_local_env(PROJECT_ROOT / ".env")
        if mode == "development" and local.get("SERVICEFLOW_ENV", mode) != mode:
            raise ImproperlyConfigured(
                "Set non-development SERVICEFLOW_ENV in the process environment."
            )
        for name, value in local.items():
            if mode == "development" or name == "SECRET_KEY" or name.startswith("TEST_DB_"):
                values.setdefault(name, value)
    env = _Environment()
    env.ENVIRON = values
    return env


def required(env, name):
    value = env.str(name, default="")
    if not value.strip():
        raise ImproperlyConfigured(f"{name} is required.")
    return value


def explicit_host(host, *, database=False):
    bracketed = host.startswith("[") and host.endswith("]")
    if (database and ":" in host) or (not database and bracketed):
        address = host if database else host[1:-1]
        try:
            IPv6Address(address)
        except ValueError:
            return False
        return "%" not in address
    name = host.removesuffix(".")
    return len(name) <= 253 and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in name.split(".")
    )


def csrf_origins(env, *, https_only=False):
    origins = env.list("CSRF_TRUSTED_ORIGINS", default=[])
    schemes = {"https"} if https_only else {"http", "https"}
    for origin in origins:
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError:
            raise ImproperlyConfigured("CSRF_TRUSTED_ORIGINS requires explicit origins.") from None
        host = parsed.netloc.rsplit(":", 1)[0] if port is not None else parsed.netloc
        if (
            parsed.scheme not in schemes
            or not explicit_host(host)
            or (port is not None and port == 0)
            or origin != f"{parsed.scheme}://{parsed.netloc}"
        ):
            raise ImproperlyConfigured("CSRF_TRUSTED_ORIGINS requires explicit origins.")
    return origins


def postgres_database(env, *, testing=False, production=False):
    prefix = "TEST_DB_" if testing else "DB_"
    name = required(env, f"{prefix}NAME")
    user = required(env, f"{prefix}USER")
    host = required(env, f"{prefix}HOST")
    if testing:
        if not re.fullmatch(r"serviceflow_test(?:_[a-z0-9_]+)?", name):
            raise ImproperlyConfigured(
                "TEST_DB_NAME must identify a dedicated ServiceFlow test database."
            )
        if user != name:
            raise ImproperlyConfigured(
                "TEST_DB_USER must match the dedicated ServiceFlow test database."
            )
        if env.ENVIRON.get("PGHOSTADDR") or env.ENVIRON.get("PGSERVICE"):
            raise ImproperlyConfigured(
                "Tests require an explicit connection without PGHOSTADDR or PGSERVICE."
            )
    if production and not explicit_host(host, database=True):
        raise ImproperlyConfigured("Production DB_HOST requires a single TCP host.")
    if not production and host not in LOOPBACK_HOSTS:
        raise ImproperlyConfigured("Local PostgreSQL settings require a loopback host.")
    port = env.int(f"{prefix}PORT", default=5432)
    if not 1 <= port <= 65535:
        raise ImproperlyConfigured(f"{prefix}PORT must be between 1 and 65535.")
    sslmode = env.str("DB_SSLMODE", default="verify-full" if production else "disable")
    if production and sslmode != "verify-full":
        raise ImproperlyConfigured("Production DB_SSLMODE must be verify-full.")
    options = {"sslmode": sslmode, "connect_timeout": 5}
    if production:
        # libpq otherwise prefers GSS encryption to TLS when both are available.
        options["gssencmode"] = "disable"
    database = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": name,
        "USER": user,
        "PASSWORD": required(env, f"{prefix}PASSWORD"),
        "HOST": host,
        "PORT": port,
        "OPTIONS": options,
    }
    if testing:
        database["TEST"] = {"NAME": name}
    return database


def _decode_key(value, name):
    try:
        key = base64.b64decode(value, altchars=b"-_", validate=True)
    except ValueError, TypeError:
        key = b""
    if len(key) != 32:
        raise ImproperlyConfigured(f"{name} requires base64-encoded 32-byte keys.")
    return key


def _keyring(env, name, active_name, *, mandatory=False):
    raw = required(env, name) if mandatory else env.str(name, default="")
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
    return {key_id: _decode_key(value, name) for key_id, value in keys.items()}, active_id


def _security_keys(env, *, mandatory):
    keys = {}
    assigned = set()
    for name, active_name, required_ring in (
        ("OTP_HMAC_KEYS", "OTP_HMAC_ACTIVE_KEY_ID", mandatory),
        ("AUTH_DELIVERY_KEYS", "AUTH_DELIVERY_ACTIVE_KEY_ID", mandatory),
        ("NOTIFICATIONS_DEDUPE_KEYS", "NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID", False),
        ("TICKETS_FINGERPRINT_KEYS", "TICKETS_FINGERPRINT_ACTIVE_KEY_ID", False),
        ("BACKOFFICE_TOTP_KEYS", "BACKOFFICE_TOTP_ACTIVE_KEY_ID", False),
        (
            "OWNER_IDENTITY_KEYS",
            "OWNER_IDENTITY_ACTIVE_KEY_ID",
            env.bool("OWNER_IDENTITY_COLLECTION_ENABLED", default=False),
        ),
        (
            "TENANT_PAYOUT_KEYS",
            "TENANT_PAYOUT_ACTIVE_KEY_ID",
            env.bool("TENANT_PAYOUT_COLLECTION_ENABLED", default=False),
        ),
    ):
        ring, active = _keyring(env, name, active_name, mandatory=required_ring)
        if assigned.intersection(ring.values()):
            raise ImproperlyConfigured(f"{name} must be distinct from other security keys.")
        assigned.update(ring.values())
        keys.update({name: ring, active_name: active})
    for name in ("RATE_LIMIT_HMAC_KEY", "PHONE_OWNERSHIP_HMAC_KEY"):
        raw = required(env, name) if mandatory else env.str(name, default="")
        key = _decode_key(raw, name) if raw else None
        if key is not None:
            if key in assigned:
                raise ImproperlyConfigured(f"{name} must be distinct from other security keys.")
            assigned.add(key)
        keys[name] = key
    return keys


def _email_and_sms_settings(env, *, mode):
    email = load_email_settings(env, mode=mode, project_root=PROJECT_ROOT)
    sms = load_sms_settings(env, mode=mode)
    return {
        "NOTIFICATION_PROVIDERS": load_provider_registry(
            env, mode=mode, project_root=PROJECT_ROOT, sms=sms, email=email
        ),
        "EMAIL_ENABLED": email.enabled,
        "EMAIL_BACKEND": email.backend,
        "EMAIL_FILE_PATH": email.file_path,
        "EMAIL_HOST": email.host,
        "EMAIL_PORT": email.port,
        "EMAIL_HOST_USER": email.username,
        "EMAIL_HOST_PASSWORD": email.password,
        "EMAIL_USE_TLS": email.use_tls,
        "EMAIL_USE_SSL": email.use_ssl,
        "EMAIL_TIMEOUT": email.timeout,
        "DEFAULT_FROM_EMAIL": email.from_address,
        "SMS": sms,
        "SMS_ENABLED": sms.enabled,
        "SMS_PROVIDER": sms.provider,
        "SMS_API_KEY": sms.api_key,
        "SMS_API_SECRET": sms.api_secret,
        "SMS_SENDER_ID": sms.sender_id,
        "SMS_API_BASE_URL": sms.api_base_url,
        "SMS_TIMEOUT_SECONDS": sms.timeout,
        "ACCOUNTS_PHONE_RECOVERY_ENABLED": env.bool(
            "ACCOUNTS_PHONE_RECOVERY_ENABLED", default=False
        ),
        "NOTIFICATIONS_DISPATCH_ENABLED": env.bool("NOTIFICATIONS_DISPATCH_ENABLED", default=False),
    }


def _celery_connection_settings(env, broker_url, *, testing):
    if env.ENVIRON.get("CELERY_BROKER_READ_URL") or env.ENVIRON.get("CELERY_BROKER_WRITE_URL"):
        raise ImproperlyConfigured("Configure the Celery endpoint only through CELERY_BROKER_URL.")
    connect_timeout = env.float("CELERY_BROKER_CONNECT_TIMEOUT", default=5)
    socket_timeout = env.float("CELERY_BROKER_SOCKET_TIMEOUT", default=5)
    if not (0 < connect_timeout <= 30 and 0 < socket_timeout <= 30):
        raise ImproperlyConfigured("Celery broker timeouts are out of range.")
    eager = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
    eager_propagates = env.bool("CELERY_TASK_EAGER_PROPAGATES", default=False)
    if not testing and (eager or eager_propagates):
        raise ImproperlyConfigured("Celery eager mode is available only in tests.")

    broker_ssl = False
    if urlsplit(broker_url).scheme == "rediss":
        broker_ssl = {"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_check_hostname": True}
    return {
        "CELERY_BROKER_URL": broker_url,
        "CELERY_BROKER_USE_SSL": broker_ssl,
        "CELERY_BROKER_CONNECTION_TIMEOUT": connect_timeout,
        "CELERY_TASK_ALWAYS_EAGER": eager,
        "CELERY_TASK_EAGER_PROPAGATES": eager_propagates,
        "CELERY_BROKER_TRANSPORT_OPTIONS": {
            "visibility_timeout": 60,
            "socket_connect_timeout": connect_timeout,
            "socket_timeout": socket_timeout,
        },
    }


def public_site_origin(value, production):
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ImproperlyConfigured("Invalid public site origin.") from None
    host = parsed.netloc.rsplit(":", 1)[0] if port is not None else parsed.netloc
    if (
        not explicit_host(host)
        or not parsed.hostname
        or parsed.scheme not in ("http", "https")
        or (parsed.scheme == "http" and (production or parsed.hostname not in LOOPBACK_HOSTS))
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or any(ord(char) <= 32 or ord(char) == 127 or char in "?#\\%" for char in value)
        or parsed.netloc.endswith(":")
        or port == 0
    ):
        raise ImproperlyConfigured("Invalid public site origin.")
    return value.rstrip("/")


def runtime_settings(env, *, mode, broker_default="", security_default=""):
    production = mode == "production"
    testing = mode == "test"
    security_enabled = env.bool("ACCOUNTS_REDIS_SECURITY_ENABLED", default=False)
    security = configured_redis(
        env, "REDIS_SECURITY", default_url=security_default, production=production
    )
    cache = configured_redis(env, "REDIS_CACHE", production=production)
    # Validate the literal URL because Celery reads the process value without interpolation.
    broker_url = env.ENVIRON.get("CELERY_BROKER_URL", broker_default)
    endpoints = [
        parse_redis_endpoint(name, url, production=production)
        for name, url in (
            ("CELERY_BROKER_URL", broker_url),
            ("REDIS_SECURITY_URL", security.url),
            ("REDIS_CACHE_URL", cache.url),
        )
        if url
    ]
    if len(set(endpoints)) != len(endpoints):
        raise ImproperlyConfigured("Security, cache, and broker require separate Redis endpoints.")
    if not testing and not broker_url:
        raise ImproperlyConfigured("CELERY_BROKER_URL is required outside tests.")
    if security_enabled and not security.url:
        raise ImproperlyConfigured("Accounts Security requires REDIS_SECURITY_URL.")
    indexing = env.bool("PUBLIC_INDEXING_ENABLED", default=False)
    origin = public_site_origin(env.str("PUBLIC_SITE_ORIGIN", default=""), production)
    if indexing and (not production or not origin):
        raise ImproperlyConfigured("Public indexing requires a production public origin.")
    if production and origin and urlsplit(origin).hostname not in env.list("ALLOWED_HOSTS"):
        raise ImproperlyConfigured("Public site origin must match an explicit allowed host.")
    owner_id = env.str("SITE_OWNER_USER_ID", default="")
    if owner_id and (not re.fullmatch(r"[1-9][0-9]{0,18}", owner_id) or int(owner_id) >= 2**63):
        raise ImproperlyConfigured("SITE_OWNER_USER_ID must be a positive Account identifier.")
    support_enabled = env.bool("PLATFORM_SUPPORT_ENABLED", default=False)
    if support_enabled and (not owner_id or not security_enabled):
        raise ImproperlyConfigured(
            "Platform support requires SITE_OWNER_USER_ID and Security Redis."
        )
    return {
        "SITE_OWNER_USER_ID": int(owner_id) if owner_id else None,
        "PLATFORM_SUPPORT_ENABLED": support_enabled,
        "BACKOFFICE_OWNER_ENABLED": env.bool("BACKOFFICE_OWNER_ENABLED", default=False),
        "PAYMENTS": load_payments(env, mode=mode),
        "BOOKINGS_PREVIEW_HOLDS": not production
        and env.bool("BOOKINGS_PREVIEW_HOLDS", default=False),
        "PUBLIC_SITE_ORIGIN": origin,
        "PUBLIC_INDEXING_ENABLED": indexing,
        "MEDICAL_DEVELOPMENT_PUBLICATION": mode == "development"
        and env.bool("MEDICAL_DEVELOPMENT_PUBLICATION", default=False),
        "LANDING_DEMO_ENABLED": mode == "development"
        and env.bool("LANDING_DEMO_ENABLED", default=False),
        "IRAN_CATALOG_PUBLICATION_ENABLED": env.bool(
            "IRAN_CATALOG_PUBLICATION_ENABLED", default=False
        ),
        "TENANT_PAYOUT_COLLECTION_ENABLED": env.bool(
            "TENANT_PAYOUT_COLLECTION_ENABLED", default=False
        ),
        "OWNER_IDENTITY_COLLECTION_ENABLED": env.bool(
            "OWNER_IDENTITY_COLLECTION_ENABLED", default=False
        ),
        "TENANT_INVITATION_ORIGIN": env.str("TENANT_INVITATION_ORIGIN", default=""),
        "TICKET_PUBLIC_ROOTS": env.list("TICKET_PUBLIC_ROOTS", default=[]),
        "STORAGES": {
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {
                "BACKEND": (
                    "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
                    if production
                    else "django.contrib.staticfiles.storage.StaticFilesStorage"
                )
            },
            "ticket_media": {
                "BACKEND": "apps.tickets.storage.TicketStorage",
                "OPTIONS": {
                    "location": env.str(
                        "TICKET_MEDIA_ROOT",
                        default=str(PROJECT_ROOT / ".local" / "ticket-media")
                        if mode == "development"
                        else "",
                    ),
                },
            },
            "tenant_media": {
                "BACKEND": "django.core.files.storage.FileSystemStorage",
                "OPTIONS": {
                    "location": (
                        env.str("TENANT_MEDIA_ROOT", default="")
                        or PROJECT_ROOT / ".local" / "tenant-media"
                    ),
                    "file_permissions_mode": 0o600,
                    "directory_permissions_mode": 0o700,
                },
            },
        },
        "ACCOUNTS_REDIS_SECURITY_ENABLED": security_enabled,
        "REDIS_SECURITY": security,
        "REDIS_CACHE": cache,
        **_security_keys(env, mandatory=security_enabled),
        **_email_and_sms_settings(env, mode=mode),
        **_celery_connection_settings(env, broker_url, testing=testing),
    }
