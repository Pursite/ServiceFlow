import environ
import pytest
from apps.notifications.provider_settings import (
    FILE_EMAIL_BACKEND,
    LOCMEM_EMAIL_BACKEND,
    SMTP_EMAIL_BACKEND,
    load_email_settings,
    load_sms_settings,
)
from django.core.exceptions import ImproperlyConfigured

EMAIL_ENV = (
    "EMAIL_ENABLED",
    "EMAIL_PROVIDER",
    "EMAIL_BACKEND",
    "EMAIL_FILE_PATH",
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_HOST_USER",
    "EMAIL_HOST_PASSWORD",
    "EMAIL_USE_TLS",
    "EMAIL_USE_SSL",
    "EMAIL_TIMEOUT",
    "DEFAULT_FROM_EMAIL",
)
SMS_ENV = (
    "SMS_ENABLED",
    "SMS_PROVIDER",
    "SMS_API_KEY",
    "SMS_API_SECRET",
    "SMS_SENDER_ID",
    "SMS_API_BASE_URL",
    "SMS_TIMEOUT_SECONDS",
    "SMS_TWILIO_ACCOUNT_SID",
    "SMS_TWILIO_PRINCIPAL_ID",
    "SMS_TWILIO_ALLOWED_REGIONS",
)


@pytest.fixture
def delivery_env(monkeypatch):
    for name in (*EMAIL_ENV, *SMS_ENV):
        monkeypatch.delenv(name, raising=False)
    return environ.Env()


@pytest.mark.parametrize(
    ("mode", "backend"), [("test", LOCMEM_EMAIL_BACKEND), ("development", FILE_EMAIL_BACKEND)]
)
def test_local_defaults_do_not_need_provider_credentials(delivery_env, tmp_path, mode, backend):
    email = load_email_settings(delivery_env, mode=mode, project_root=tmp_path)
    sms = load_sms_settings(delivery_env, mode=mode)
    assert email.enabled
    assert email.backend == backend
    assert email.file_path == tmp_path / ".local/mail"
    assert sms.enabled
    assert sms.provider == "fake"


@pytest.mark.parametrize("mode", ["development", "test"])
def test_local_smtp_and_real_sms_are_rejected(delivery_env, monkeypatch, tmp_path, mode):
    monkeypatch.setenv("EMAIL_BACKEND", SMTP_EMAIL_BACKEND)
    monkeypatch.setenv("SMS_PROVIDER", "some-provider")
    with pytest.raises(ImproperlyConfigured, match="Email backend is unsafe"):
        load_email_settings(delivery_env, mode=mode, project_root=tmp_path)
    with pytest.raises(ImproperlyConfigured, match="require the fake SMS"):
        load_sms_settings(delivery_env, mode=mode)


def test_enabled_production_smtp_requires_credentials(delivery_env, monkeypatch, tmp_path):
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_HOST", "smtp.example.org")
    monkeypatch.setenv("EMAIL_USE_TLS", "true")
    monkeypatch.setenv("DEFAULT_FROM_EMAIL", "accounts@example.org")
    with pytest.raises(ImproperlyConfigured, match="configured SMTP"):
        load_email_settings(delivery_env, mode="production", project_root=tmp_path)


def test_production_smtp_accepts_explicit_configuration(delivery_env, monkeypatch, tmp_path):
    synthetic_password = "synthetic-test-password"
    for name, value in {
        "EMAIL_ENABLED": "true",
        "EMAIL_HOST": "smtp.example.org",
        "EMAIL_HOST_USER": "smtp-test",
        "EMAIL_HOST_PASSWORD": synthetic_password,
        "EMAIL_USE_TLS": "true",
        "DEFAULT_FROM_EMAIL": "accounts@example.org",
    }.items():
        monkeypatch.setenv(name, value)
    email = load_email_settings(delivery_env, mode="production", project_root=tmp_path)
    assert email.backend == SMTP_EMAIL_BACKEND
    assert email.use_tls and not email.use_ssl
    assert synthetic_password not in repr(email)


def test_starttls_and_implicit_tls_cannot_both_be_enabled(delivery_env, monkeypatch, tmp_path):
    monkeypatch.setenv("EMAIL_USE_TLS", "true")
    monkeypatch.setenv("EMAIL_USE_SSL", "true")
    with pytest.raises(ImproperlyConfigured, match="mutually exclusive"):
        load_email_settings(delivery_env, mode="production", project_root=tmp_path)


def test_production_sms_rejects_fake_provider(delivery_env, monkeypatch):
    assert not load_sms_settings(delivery_env, mode="production").enabled
    monkeypatch.setenv("SMS_ENABLED", "true")
    monkeypatch.setenv("SMS_PROVIDER", "fake")
    with pytest.raises(ImproperlyConfigured, match="registered real provider"):
        load_sms_settings(delivery_env, mode="production")


@pytest.mark.parametrize(
    "overrides",
    (
        {},
        {"SMS_API_BASE_URL": "https://other.example"},
        {"SMS_TWILIO_ALLOWED_REGIONS": "IR,US"},
        {"SMS_TWILIO_PRINCIPAL_ID": "UNSAFE principal identifier"},
    ),
)
def test_production_twilio_environment_validates_credentials_origin_and_market(
    delivery_env, monkeypatch, overrides
):
    secret = "synthetic-test-key-secret"
    for name, value in {
        "SMS_ENABLED": "true",
        "SMS_PROVIDER": "twilio",
        "SMS_TWILIO_ACCOUNT_SID": "AC" + "1" * 32,
        "SMS_TWILIO_PRINCIPAL_ID": "verified-messaging-principal",
        "SMS_TWILIO_ALLOWED_REGIONS": "US,DE",
        "SMS_API_KEY": "SK" + "2" * 32,
        "SMS_API_SECRET": secret,
        "SMS_SENDER_ID": "+12025550123",
        **overrides,
    }.items():
        monkeypatch.setenv(name, value)
    if overrides:
        with pytest.raises(ImproperlyConfigured, match="Production Twilio settings") as error:
            load_sms_settings(delivery_env, mode="production")
        assert all(value not in str(error.value) for value in overrides.values())
    else:
        sms = load_sms_settings(delivery_env, mode="production")
        assert sms.api_base_url == "https://api.twilio.com"
        assert sms.twilio_allowed_regions == {"US", "DE"}
        assert sms.twilio_principal_id == "verified-messaging-principal"
        assert sms.enabled
        assert secret not in repr(sms)
