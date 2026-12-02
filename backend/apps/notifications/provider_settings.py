"""Decode delivery configuration supplied by Django's environment loader."""

import json
import re
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import validate_email
from phonenumbers import SUPPORTED_REGIONS

FILE_EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
LOCMEM_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
SMTP_EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
TWILIO_API_BASE_URL = "https://api.twilio.com"

EMAIL_BACKENDS = {
    "file": FILE_EMAIL_BACKEND,
    "locmem": LOCMEM_EMAIL_BACKEND,
    "smtp": SMTP_EMAIL_BACKEND,
}
EMAIL_DEFAULTS = {"development": "file", "test": "locmem", "production": "smtp"}


@dataclass(frozen=True, repr=False)
class EmailSettings:
    enabled: bool
    backend: str
    file_path: Path
    host: str = ""
    port: int = 587
    username: str = ""
    password: str = ""
    use_tls: bool = False
    use_ssl: bool = False
    timeout: int = 5
    from_address: str = "serviceflow@example.invalid"


@dataclass(frozen=True, repr=False)
class SMSSettings:
    enabled: bool
    provider: str
    api_key: str = ""
    api_secret: str = ""
    sender_id: str = ""
    api_base_url: str = TWILIO_API_BASE_URL
    timeout: int = 5
    twilio_account_sid: str = ""
    twilio_principal_id: str = ""
    twilio_allowed_regions: frozenset[str] = frozenset()


def _env(env, kind, name, default):
    try:
        return getattr(env, kind)(name, default=default)
    except ImproperlyConfigured, TypeError, ValueError:
        raise ImproperlyConfigured(f"Invalid {name} setting.") from None


def _host_is_valid(host):
    try:
        ip_address(host)
    except ValueError:
        return bool(
            len(host) <= 253
            and all(
                re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                for label in host.removesuffix(".").split(".")
            )
        )
    return True


def _file_path(project_root, value):
    try:
        return (project_root / value).resolve()
    except OSError, RuntimeError, ValueError:
        raise ImproperlyConfigured("Invalid email file path.") from None


def _validate_email(config, *, mode):
    if not 1 <= config.port <= 65535 or not 1 <= config.timeout <= 5:
        raise ImproperlyConfigured("EMAIL_PORT or EMAIL_TIMEOUT is out of range.")
    if config.use_tls and config.use_ssl:
        raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL are mutually exclusive.")
    if mode == "production" and config.enabled:
        try:
            validate_email(config.from_address)
        except ValidationError:
            raise ImproperlyConfigured("Production requires a valid DEFAULT_FROM_EMAIL.") from None
        if (
            not _host_is_valid(config.host)
            or not all(value.strip() for value in (config.username, config.password))
            or not (config.use_tls or config.use_ssl)
            or config.from_address.lower().endswith((".invalid", ".example", ".test", ".localhost"))
        ):
            raise ImproperlyConfigured(
                "Production requires configured SMTP, TLS, and a real sender."
            )
    return config


def _validate_twilio(config):
    if (
        config.api_base_url != TWILIO_API_BASE_URL
        or not re.fullmatch(r"AC[0-9a-fA-F]{32}", config.twilio_account_sid)
        or not re.fullmatch(r"SK[0-9a-fA-F]{32}", config.api_key)
        or (
            config.twilio_principal_id
            and not re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", config.twilio_principal_id)
        )
        or not re.fullmatch(r"[!-~]{1,128}", config.api_secret)
        or not re.fullmatch(r"(?:\+[1-9][0-9]{7,14}|[A-Za-z][A-Za-z0-9 ]{0,10})", config.sender_id)
        or not config.twilio_allowed_regions
        or not config.twilio_allowed_regions <= SUPPORTED_REGIONS
        or "IR" in config.twilio_allowed_regions
    ):
        raise ImproperlyConfigured(
            "Production Twilio settings require valid credentials, sender, and supported regions."
        )


def load_email_settings(env, *, mode, project_root):
    from .registry import EMAIL_REGISTRATIONS

    provider = _env(env, "str", "EMAIL_PROVIDER", "")
    backend = _env(env, "str", "EMAIL_BACKEND", "")
    if provider:
        selected_backend = EMAIL_BACKENDS.get(provider)
        if selected_backend is None:
            raise ImproperlyConfigured("Unknown EMAIL_PROVIDER.")
        if backend and backend != selected_backend:
            raise ImproperlyConfigured("EMAIL_PROVIDER and EMAIL_BACKEND disagree.")
        backend = selected_backend
    backend = backend or EMAIL_BACKENDS[EMAIL_DEFAULTS[mode]]
    registration = EMAIL_REGISTRATIONS.get(backend)
    if registration is None or mode not in registration.modes:
        raise ImproperlyConfigured("Email backend is unsafe for this environment.")
    config = EmailSettings(
        enabled=_env(env, "bool", "EMAIL_ENABLED", mode != "production"),
        backend=backend,
        file_path=_file_path(project_root, _env(env, "str", "EMAIL_FILE_PATH", ".local/mail")),
        host=_env(env, "str", "EMAIL_HOST", ""),
        port=_env(env, "int", "EMAIL_PORT", 587),
        username=_env(env, "str", "EMAIL_HOST_USER", ""),
        password=_env(env, "str", "EMAIL_HOST_PASSWORD", ""),
        use_tls=_env(env, "bool", "EMAIL_USE_TLS", False),
        use_ssl=_env(env, "bool", "EMAIL_USE_SSL", False),
        timeout=_env(env, "int", "EMAIL_TIMEOUT", 5),
        from_address=_env(env, "str", "DEFAULT_FROM_EMAIL", "serviceflow@example.invalid"),
    )
    return registration.validate(config, mode=mode)


def load_sms_settings(env, *, mode):
    from .registry import SMS_REGISTRATIONS

    provider = _env(env, "str", "SMS_PROVIDER", "" if mode == "production" else "fake")
    enabled = _env(env, "bool", "SMS_ENABLED", mode != "production")
    registration = SMS_REGISTRATIONS.get(provider)
    if mode != "production" and (registration is None or mode not in registration.modes):
        raise ImproperlyConfigured("Development and tests require the fake SMS provider.")
    if (
        mode == "production"
        and (enabled or provider)
        and (registration is None or mode not in registration.modes)
    ):
        raise ImproperlyConfigured("Production SMS requires a registered real provider.")
    config = SMSSettings(
        enabled=enabled,
        provider=provider,
        api_key=_env(env, "str", "SMS_API_KEY", ""),
        api_secret=_env(env, "str", "SMS_API_SECRET", ""),
        sender_id=_env(env, "str", "SMS_SENDER_ID", ""),
        api_base_url=_env(env, "str", "SMS_API_BASE_URL", "") or TWILIO_API_BASE_URL,
        twilio_account_sid=_env(env, "str", "SMS_TWILIO_ACCOUNT_SID", ""),
        twilio_principal_id=_env(env, "str", "SMS_TWILIO_PRINCIPAL_ID", ""),
        twilio_allowed_regions=frozenset(_env(env, "list", "SMS_TWILIO_ALLOWED_REGIONS", [])),
        timeout=_env(env, "int", "SMS_TIMEOUT_SECONDS", 5),
    )
    if not 1 <= config.timeout <= 5:
        raise ImproperlyConfigured("SMS_TIMEOUT_SECONDS must be between 1 and 5.")
    if enabled and registration is not None:
        registration.validate(config, mode=mode)
    return config


def _json_pairs(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError
    return values


def _json_setting(env, name, default):
    value = _env(env, "str", name, default) or default
    try:
        if len(value) > 32768:
            raise ValueError
        return json.loads(value, object_pairs_hook=_json_pairs)
    except ValueError, RecursionError:
        raise ImproperlyConfigured(f"Invalid {name} setting.") from None


def _checked_fields(raw, fields):
    if not isinstance(raw, dict) or any(
        name not in fields or type(value) is not fields[name] for name, value in raw.items()
    ):
        raise ImproperlyConfigured("Invalid retained provider settings.")
    return raw.copy()


def retained_twilio(raw, *, project_root):
    fields = {
        "api_key": str,
        "api_secret": str,
        "sender_id": str,
        "api_base_url": str,
        "twilio_account_sid": str,
        "twilio_principal_id": str,
        "twilio_allowed_regions": list,
        "timeout": int,
    }
    values = _checked_fields(raw, fields)
    regions = values.pop("twilio_allowed_regions", [])
    if not all(isinstance(region, str) for region in regions):
        raise ImproperlyConfigured("Invalid retained provider settings.")
    config = SMSSettings(True, "twilio", twilio_allowed_regions=frozenset(regions), **values)
    if not 1 <= config.timeout <= 5:
        raise ImproperlyConfigured("SMS_TIMEOUT_SECONDS must be between 1 and 5.")
    return config


def retained_email(raw, *, backend, project_root):
    fields = {
        "file_path": str,
        "host": str,
        "port": int,
        "username": str,
        "password": str,
        "use_tls": bool,
        "use_ssl": bool,
        "timeout": int,
        "from_address": str,
    }
    values = _checked_fields(raw, fields)
    file_path = _file_path(project_root, values.pop("file_path", ".local/mail"))
    return EmailSettings(True, backend, file_path, **values)


def retained_fake_sms(raw, *, project_root):
    _checked_fields(raw, {})
    return SMSSettings(True, "fake")


def load_provider_registry(env, *, mode, project_root, sms=None, email=None):
    from .registry import build_registry

    return build_registry(
        mode=mode,
        project_root=project_root,
        sms=sms if sms is not None else load_sms_settings(env, mode=mode),
        email=email
        if email is not None
        else load_email_settings(env, mode=mode, project_root=project_root),
        retained=_json_setting(env, "NOTIFICATIONS_RETAINED_PROFILES", "[]"),
        legacy_pins=_json_setting(env, "NOTIFICATIONS_LEGACY_ROUTE_PINS", "{}"),
    )
