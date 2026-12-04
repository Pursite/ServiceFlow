import base64
import json
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


def production_environment():
    def key():
        return base64.b64encode(secrets.token_bytes(32)).decode()

    values = {
        "SECRET_KEY": secrets.token_urlsafe(48),
        "ALLOWED_HOSTS": "api.example.test,[::1]",
        "CSRF_TRUSTED_ORIGINS": "https://app.example.test:8443,https://[::1]",
        "DB_NAME": "serviceflow",
        "DB_USER": "application",
        "DB_HOST": "db.example.test",
        "DB_PASSWORD": secrets.token_hex(16),
        "DB_SSLMODE": "verify-full",
        "ACCOUNTS_REDIS_SECURITY_ENABLED": "true",
        "REDIS_SECURITY_URL": "rediss://app:synthetic@security.example.test/0?ssl_cert_reqs=required",
        "CELERY_BROKER_URL": (
            "rediss://app:synthetic@broker.example.test/0?ssl_cert_reqs=required&ssl_check_hostname=true"
        ),
        "RATE_LIMIT_HMAC_KEY": key(),
        "PHONE_OWNERSHIP_HMAC_KEY": key(),
    }
    for purpose in ("OTP_HMAC", "AUTH_DELIVERY", "NOTIFICATIONS_DEDUPE"):
        values[f"{purpose}_KEYS"] = json.dumps({"current": key(), "previous": key()})
        values[f"{purpose}_ACTIVE_KEY_ID"] = "current"
    return values


@pytest.fixture
def run_settings(tmp_path):
    def run(*, mode=None, module="config.settings", values=None, code="", output_error=None):
        env = {"PYTHONPATH": str(BACKEND), "DJANGO_SETTINGS_MODULE": module, **(values or {})}
        if mode is not None:
            env["SERVICEFLOW_ENV"] = mode
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                """
import os
import ssl
import sys
from pathlib import Path
from unittest.mock import patch

import django
from config.settings import base
from django.conf import settings

assert base.BASE_DIR == Path(sys.argv[2])
assert base.PROJECT_ROOT == Path(sys.argv[2]).parent
assert base.STATIC_ROOT == base.BASE_DIR / 'staticfiles'
base.PROJECT_ROOT = Path(sys.argv[1])
patch('socket.socket.connect', side_effect=AssertionError('Unexpected network connection.')).start()
if os.environ.get('SERVICEFLOW_ENV') == 'production':
    patch.object(base, 'read_local_env', side_effect=AssertionError('Production read local .env.')).start()
django.setup()
"""
                + code,
                str(tmp_path),
                str(BACKEND),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if output_error is None:
            assert result.returncode == 0, result.stderr
        else:
            assert result.returncode != 0
            assert f"ImproperlyConfigured: {output_error}" in result.stderr
            assert "redaction-sentinel" not in result.stderr
        return result

    return run


def test_default_development_uses_local_file_and_process_precedence(tmp_path, run_settings):
    (tmp_path / ".env").write_text(
        "SERVICEFLOW_ENV=development\nDEBUG=true\nSECRET_KEY=local-fixture\n"
        "DB_NAME=local\nDB_USER=local\nDB_HOST=127.0.0.1\nDB_PASSWORD=fixture-only\n"
        "DB_PORT=5433\nEMAIL_FILE_PATH=.local/capture\n",
        encoding="utf-8",
    )
    run_settings(
        values={"DB_NAME": "process-override"},
        code="""
from config import settings as entry
from config.celery import app

assert not settings.TESTING and not settings.PRODUCTION and settings.DEBUG
assert settings.SECRET_KEY == 'local-fixture' and 'SECRET_KEY' not in os.environ
assert settings.DATABASES['default']['NAME'] == 'process-override'
assert settings.DATABASES['default']['PORT'] == 5433
assert entry.DATABASES == settings.DATABASES and 'DATABASES' in dir(entry)
assert settings.EMAIL_BACKEND.endswith('.filebased.EmailBackend')
assert settings.EMAIL_FILE_PATH == base.PROJECT_ROOT / '.local/capture'
assert settings.SMS_PROVIDER == 'fake'
assert settings.REDIS_SECURITY.url == 'redis://127.0.0.1:6381/0'
assert app.conf.broker_url == 'redis://127.0.0.1:6379/14'
assert app.conf.task_routes['notifications.deliver']['queue'] == 'notifications'
assert app.conf.accept_content == ['json']
assert not settings.SESSION_COOKIE_SECURE and not settings.SECURE_SSL_REDIRECT
""",
    )


def test_dev_dotenv_cannot_select_production(tmp_path, run_settings):
    (tmp_path / ".env").write_text("SERVICEFLOW_ENV=production\n", encoding="utf-8")
    run_settings(output_error="Set non-development SERVICEFLOW_ENV in the process environment.")


@pytest.fixture
def local_test_env(tmp_path):
    (tmp_path / ".env").write_text(
        "SERVICEFLOW_ENV=development\nDEBUG=true\nSECRET_KEY=local-fixture\n"
        "DB_NAME=serviceflow\nDB_HOST=127.0.0.1\nDB_USER=armin\nDB_PASSWORD=local-only\n"
        "TEST_DB_NAME=serviceflow_test_security\nTEST_DB_USER=serviceflow_test_security\n"
        "TEST_DB_HOST=127.0.0.1\nTEST_DB_PASSWORD=test-fixture\nTEST_DB_PORT=5433\n"
        "EMAIL_BACKEND=django.core.mail.backends.filebased.EmailBackend\n"
        "ACCOUNTS_REDIS_SECURITY_ENABLED=true\nREDIS_SECURITY_URL=redis://127.0.0.1:6381/0\n"
        "CELERY_BROKER_URL=redis://127.0.0.1:6379/14\n",
        encoding="utf-8",
    )


def test_explicit_test_settings_ignore_development_configuration(run_settings, local_test_env):
    run_settings(
        mode="test",
        module="config.settings.test",
        values={"CELERY_TASK_ALWAYS_EAGER": "true", "CELERY_TASK_EAGER_PROPAGATES": "true"},
        code="""
from config.celery import app

assert settings.TESTING and not settings.PRODUCTION and not settings.DEBUG
database = settings.DATABASES['default']
assert database['NAME'] == database['USER'] == database['TEST']['NAME'] == 'serviceflow_test_security'
assert database['PASSWORD'] == 'test-fixture'
assert settings.EMAIL_BACKEND.endswith('.locmem.EmailBackend')
assert settings.SMS_PROVIDER == 'fake'
assert not settings.REDIS_SECURITY.url and not settings.ACCOUNTS_REDIS_SECURITY_ENABLED
assert not settings.CELERY_BROKER_URL
assert app.conf.task_always_eager and app.conf.task_eager_propagates
""",
    )


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("TEST_DB_NAME", "serviceflow", "TEST_DB_NAME must identify a dedicated"),
        ("TEST_DB_USER", "armin", "TEST_DB_USER must match"),
        ("TEST_DB_PASSWORD", "", "TEST_DB_PASSWORD is required"),
        ("TEST_DB_HOST", "remote.example.test", "Local PostgreSQL settings require a loopback"),
        ("PGHOSTADDR", "192.0.2.1", "Tests require an explicit connection"),
        ("PGSERVICE", "production", "Tests require an explicit connection"),
        (
            "CELERY_BROKER_URL",
            "redis://remote.example.test/0",
            "CELERY_BROKER_URL must use a loopback",
        ),
    ],
)
def test_test_settings_reject_unsafe_connections(run_settings, local_test_env, name, value, error):
    run_settings(mode="test", values={name: value}, output_error=error)


@pytest.mark.parametrize(
    ("mode", "module", "error"),
    [
        ("staging", "config.settings", "SERVICEFLOW_ENV must be development, test, or production"),
        ("", "config.settings", "SERVICEFLOW_ENV must be development, test, or production"),
        (
            None,
            "config.settings.production",
            "config.settings.production requires SERVICEFLOW_ENV=production",
        ),
        (None, "config.settings.test", "config.settings.test requires SERVICEFLOW_ENV=test"),
        (
            "production",
            "config.settings.development",
            "config.settings.development requires SERVICEFLOW_ENV=development",
        ),
        (
            "production",
            "config.settings.test",
            "config.settings.test requires SERVICEFLOW_ENV=test",
        ),
    ],
)
def test_no_environment_fallback(run_settings, mode, module, error):
    run_settings(mode=mode, module=module, values=production_environment(), output_error=error)


def test_production_loads_django_and_verified_redis_clients(run_settings):
    run_settings(
        mode="production",
        values=production_environment(),
        code="""
from config.asgi import application as asgi
from config.celery import app
from config.redis_clients import redis_client
from config.settings import production
from config.wsgi import application as wsgi
from django.test import RequestFactory
from redis.backoff import NoBackoff
from redis.retry import Retry

assert callable(asgi) and callable(wsgi)
assert settings.PRODUCTION and not settings.TESTING and not settings.DEBUG and production.PRODUCTION
assert settings.SESSION_ENGINE == 'django.contrib.sessions.backends.db'
assert settings.SESSION_COOKIE_HTTPONLY and settings.CSRF_COOKIE_HTTPONLY
assert settings.SESSION_COOKIE_SAMESITE == settings.CSRF_COOKIE_SAMESITE == 'Lax'
assert settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE and settings.SECURE_SSL_REDIRECT
assert not RequestFactory().get('/', HTTP_X_FORWARDED_PROTO='https').is_secure()
assert settings.SECURE_HSTS_SECONDS == 0
assert not settings.SECURE_HSTS_INCLUDE_SUBDOMAINS and not settings.SECURE_HSTS_PRELOAD
assert settings.DATABASES['default']['OPTIONS']['sslmode'] == 'verify-full'
assert settings.DATABASES['default']['OPTIONS']['gssencmode'] == 'disable'
assert settings.ACCOUNTS_REDIS_SECURITY_ENABLED
assert not settings.EMAIL_ENABLED and not settings.SMS_ENABLED
connection = app.connection_for_write()
assert connection.ssl['ssl_cert_reqs'] == ssl.CERT_REQUIRED
assert connection.ssl['ssl_check_hostname'] is True
assert app.conf.task_serializer == 'json' and app.conf.accept_content == ['json']
kwargs = redis_client(settings.REDIS_SECURITY).connection_pool.connection_kwargs
assert kwargs['ssl_cert_reqs'] == 'required' and kwargs['ssl_check_hostname'] is True
assert kwargs['retry'] == Retry(NoBackoff(), 0)
""",
    )


def test_explicit_production_module_honors_trusted_proxy_and_hsts(run_settings):
    run_settings(
        mode="production",
        module="config.settings.production",
        values={
            **production_environment(),
            "TRUST_PROXY_HTTPS_HEADER": "true",
            "SECURE_HSTS_SECONDS": "300",
        },
        code="""
from django.test import RequestFactory

assert settings.PRODUCTION and settings.SECURE_HSTS_SECONDS == 300
assert RequestFactory().get('/', HTTP_X_FORWARDED_PROTO='https').is_secure()
assert not RequestFactory().get('/', HTTP_X_FORWARDED_PROTO='http').is_secure()
assert not settings.SECURE_HSTS_INCLUDE_SUBDOMAINS and not settings.SECURE_HSTS_PRELOAD
""",
    )


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("DEBUG", "true", "DEBUG must be false outside development"),
        ("SECRET_KEY", "redaction-sentinel", "Production requires a strong SECRET_KEY"),
        ("SECRET_KEY", "", "SECRET_KEY is required"),
        ("ALLOWED_HOSTS", "*", "Production ALLOWED_HOSTS requires explicit host names"),
        (
            "ALLOWED_HOSTS",
            "https://example.test",
            "Production ALLOWED_HOSTS requires explicit host names",
        ),
        (
            "ALLOWED_HOSTS",
            "example.test:443",
            "Production ALLOWED_HOSTS requires explicit host names",
        ),
        ("ALLOWED_HOSTS", "", "Production ALLOWED_HOSTS requires explicit host names"),
        (
            "CSRF_TRUSTED_ORIGINS",
            "http://app.example.test",
            "CSRF_TRUSTED_ORIGINS requires explicit origins",
        ),
        (
            "CSRF_TRUSTED_ORIGINS",
            "https://app.example.test:invalid",
            "CSRF_TRUSTED_ORIGINS requires explicit origins",
        ),
        (
            "CSRF_TRUSTED_ORIGINS",
            "https://app.example.test/path",
            "CSRF_TRUSTED_ORIGINS requires explicit origins",
        ),
        (
            "CSRF_TRUSTED_ORIGINS",
            "https://redaction-sentinel@app.example.test",
            "CSRF_TRUSTED_ORIGINS requires explicit origins",
        ),
        ("DB_SSLMODE", "require", "Production DB_SSLMODE must be verify-full"),
        ("DB_HOST", "/var/run/postgresql", "Production DB_HOST requires a single TCP host"),
        ("DB_PORT", "redaction-sentinel", "DB_PORT has an invalid value"),
        ("SECURE_HSTS_SECONDS", "-1", "SECURE_HSTS_SECONDS cannot be negative"),
        (
            "ACCOUNTS_REDIS_SECURITY_ENABLED",
            "false",
            "Production requires ACCOUNTS_REDIS_SECURITY_ENABLED=true",
        ),
        ("REDIS_SECURITY_URL", "", "Accounts Security requires REDIS_SECURITY_URL"),
        (
            "REDIS_SECURITY_URL",
            "redis://app:synthetic@security.example.test/0",
            "REDIS_SECURITY_URL requires authenticated Redis with verified TLS",
        ),
        (
            "CELERY_BROKER_URL",
            "rediss://broker.example.test/0?ssl_cert_reqs=required",
            "CELERY_BROKER_URL requires authenticated Redis with verified TLS",
        ),
        (
            "CELERY_BROKER_URL",
            "rediss://app:synthetic@broker.example.test/0?ssl_cert_reqs=required",
            "CELERY_BROKER_URL requires ssl_check_hostname=true",
        ),
        (
            "CELERY_BROKER_READ_URL",
            "redis://broker.example.test/0",
            "Configure the Celery endpoint only through CELERY_BROKER_URL",
        ),
        (
            "CELERY_BROKER_WRITE_URL",
            "redis://broker.example.test/0",
            "Configure the Celery endpoint only through CELERY_BROKER_URL",
        ),
        (
            "CELERY_BROKER_URL",
            "rediss://app:redaction-sentinel;alternate@broker.example.test/0?ssl_cert_reqs=required",
            "CELERY_BROKER_URL must be a single Redis URL",
        ),
        (
            "REDIS_CACHE_URL",
            "rediss://app:synthetic@security.example.test/1?ssl_cert_reqs=required",
            "Security, cache, and broker require separate Redis endpoints",
        ),
        ("OTP_HMAC_KEYS", "", "OTP_HMAC_KEYS is required"),
        ("OTP_HMAC_ACTIVE_KEY_ID", "missing", "OTP_HMAC_KEYS must contain the active key"),
        ("AUTH_DELIVERY_KEYS", "", "AUTH_DELIVERY_KEYS is required"),
        ("PHONE_OWNERSHIP_HMAC_KEY", "", "PHONE_OWNERSHIP_HMAC_KEY is required"),
        ("RATE_LIMIT_HMAC_KEY", "", "RATE_LIMIT_HMAC_KEY is required"),
        (
            "RATE_LIMIT_HMAC_KEY",
            "redaction-sentinel",
            "RATE_LIMIT_HMAC_KEY requires base64-encoded 32-byte keys",
        ),
        ("SMS_ENABLED", "true", "Production SMS requires a registered real provider"),
        ("EMAIL_ENABLED", "true", "Production requires configured SMTP, TLS, and a real sender"),
        ("CELERY_TASK_ALWAYS_EAGER", "true", "Celery eager mode is available only in tests"),
    ],
)
def test_production_rejects_invalid_configuration(run_settings, name, value, error):
    run_settings(
        mode="production", values={**production_environment(), name: value}, output_error=error
    )


def test_production_does_not_fall_back_to_dotenv(run_settings, tmp_path):
    env = production_environment()
    (tmp_path / ".env").write_text(f"SECRET_KEY={env.pop('SECRET_KEY')}\n", encoding="utf-8")
    run_settings(mode="production", values=env, output_error="SECRET_KEY is required")


@pytest.mark.parametrize(
    "setting", ["AUTH_DELIVERY_KEYS", "NOTIFICATIONS_DEDUPE_KEYS", "PHONE_OWNERSHIP_HMAC_KEY"]
)
def test_inactive_key_cannot_be_reused_for_other_purposes(run_settings, setting):
    env = production_environment()
    reused = json.loads(env["OTP_HMAC_KEYS"])["previous"]
    env[setting] = json.dumps({"current": reused}) if setting.endswith("_KEYS") else reused
    run_settings(
        mode="production",
        values=env,
        output_error=f"{setting} must be distinct from other security keys",
    )


@pytest.mark.parametrize("configured", ["0", "-1", "abc", "+15", "01", "9223372036854775808"])
def test_malformed_site_owner_id_fails_closed(run_settings, configured):
    run_settings(
        mode="production",
        values={**production_environment(), "SITE_OWNER_USER_ID": configured},
        output_error="SITE_OWNER_USER_ID must be a positive Account identifier.",
    )


def test_site_owner_configuration_is_explicit_and_does_not_enable_support(run_settings):
    run_settings(
        mode="production",
        values=production_environment(),
        code="assert settings.SITE_OWNER_USER_ID is None and not settings.PLATFORM_SUPPORT_ENABLED",
    )
    run_settings(
        mode="production",
        values={**production_environment(), "SITE_OWNER_USER_ID": "15"},
        code="assert settings.SITE_OWNER_USER_ID == 15 and not settings.PLATFORM_SUPPORT_ENABLED",
    )
