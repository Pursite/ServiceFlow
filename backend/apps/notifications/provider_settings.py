import re
from dataclasses import dataclass, field
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import validate_email
from phonenumbers import SUPPORTED_REGIONS

FILE_EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
LOCMEM_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
SMTP_EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
TWILIO_API_BASE_URL = "https://api.twilio.com"


@dataclass(frozen=True)
class EmailSettings:
    enabled: bool
    backend: str
    file_path: Path
    host: str
    port: int
    username: str = field(repr=False)
    password: str = field(repr=False)
    use_tls: bool
    use_ssl: bool
    timeout: int
    from_address: str


@dataclass(frozen=True)
class SMSSettings:
    enabled: bool
    provider: str
    api_key: str = field(repr=False)
    api_secret: str = field(repr=False)
    sender_id: str
    api_base_url: str = field(repr=False)
    timeout: int
    twilio_account_sid: str
    twilio_allowed_regions: frozenset[str]


def load_email_settings(env, *, mode, project_root):
    safe_backend = LOCMEM_EMAIL_BACKEND if mode == "test" else FILE_EMAIL_BACKEND
    default_backend = SMTP_EMAIL_BACKEND if mode == "production" else safe_backend
    settings = EmailSettings(
        enabled=env.bool("EMAIL_ENABLED", default=mode != "production"),
        backend=env.str("EMAIL_BACKEND", default=default_backend),
        file_path=project_root / env.str("EMAIL_FILE_PATH", default=".local/mail"),
        host=env.str("EMAIL_HOST", default=""),
        port=env.int("EMAIL_PORT", default=587),
        username=env.str("EMAIL_HOST_USER", default=""),
        password=env.str("EMAIL_HOST_PASSWORD", default=""),
        use_tls=env.bool("EMAIL_USE_TLS", default=False),
        use_ssl=env.bool("EMAIL_USE_SSL", default=False),
        timeout=env.int("EMAIL_TIMEOUT", default=5),
        from_address=env.str("DEFAULT_FROM_EMAIL", default="serviceflow@example.invalid"),
    )
    if mode != "production" and settings.backend != safe_backend:
        raise ImproperlyConfigured("Email backend is unsafe for this environment.")
    if not 1 <= settings.port <= 65535 or not 1 <= settings.timeout <= 5:
        raise ImproperlyConfigured("EMAIL_PORT or EMAIL_TIMEOUT is out of range.")
    if settings.use_tls and settings.use_ssl:
        raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL are mutually exclusive.")
    if mode == "production" and settings.enabled:
        try:
            validate_email(settings.from_address)
        except ValidationError:
            raise ImproperlyConfigured("Production requires a valid DEFAULT_FROM_EMAIL.") from None
        if (
            settings.backend != SMTP_EMAIL_BACKEND
            or not all(
                value.strip() for value in (settings.host, settings.username, settings.password)
            )
            or not (settings.use_tls or settings.use_ssl)
            or settings.from_address.lower().endswith(
                (".invalid", ".example", ".test", ".localhost")
            )
        ):
            raise ImproperlyConfigured(
                "Production requires configured SMTP, TLS, and a real sender."
            )
    return settings


def load_sms_settings(env, *, mode):
    settings = SMSSettings(
        enabled=env.bool("SMS_ENABLED", default=mode != "production"),
        provider=env.str("SMS_PROVIDER", default="fake" if mode != "production" else ""),
        api_key=env.str("SMS_API_KEY", default=""),
        api_secret=env.str("SMS_API_SECRET", default=""),
        sender_id=env.str("SMS_SENDER_ID", default=""),
        api_base_url=env.str("SMS_API_BASE_URL", default="") or TWILIO_API_BASE_URL,
        twilio_account_sid=env.str("SMS_TWILIO_ACCOUNT_SID", default=""),
        twilio_allowed_regions=frozenset(env.list("SMS_TWILIO_ALLOWED_REGIONS", default=[])),
        timeout=env.int("SMS_TIMEOUT_SECONDS", default=5),
    )
    if not 1 <= settings.timeout <= 5:
        raise ImproperlyConfigured("SMS_TIMEOUT_SECONDS must be between 1 and 5.")
    if mode != "production" and settings.provider != "fake":
        raise ImproperlyConfigured("Development and tests require the fake SMS provider.")
    if mode == "production" and settings.enabled:
        if settings.provider != "twilio":
            raise ImproperlyConfigured("Production SMS requires a registered real provider.")
        if (
            settings.api_base_url != TWILIO_API_BASE_URL
            or not re.fullmatch(r"AC[0-9a-fA-F]{32}", settings.twilio_account_sid)
            or not re.fullmatch(r"SK[0-9a-fA-F]{32}", settings.api_key)
            or not re.fullmatch(r"[!-~]{1,128}", settings.api_secret)
            or not re.fullmatch(
                r"(?:\+[1-9][0-9]{7,14}|[A-Za-z][A-Za-z0-9 ]{0,10})", settings.sender_id
            )
            or not settings.twilio_allowed_regions
            or not settings.twilio_allowed_regions <= SUPPORTED_REGIONS
            or "IR" in settings.twilio_allowed_regions
        ):
            raise ImproperlyConfigured(
                "Production Twilio settings require valid credentials, sender, and supported regions."
            )
    return settings
