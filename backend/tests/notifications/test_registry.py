from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import environ
import pytest
from apps.notifications.adapters.email import DjangoEmailProvider
from apps.notifications.adapters.fake import FakeSMSProvider
from apps.notifications.adapters.twilio import TwilioSMSProvider
from apps.notifications.contracts import ProviderUnavailable
from apps.notifications.provider_settings import (
    SMTP_EMAIL_BACKEND,
    EmailSettings,
    SMSSettings,
    load_provider_registry,
)
from apps.notifications.registry import (
    FAMILY_REGISTRATIONS,
    CapabilityRequest,
    build_registry,
    configured_profile,
)
from django.core.exceptions import ImproperlyConfigured


def twilio_values(**changes):
    return {
        "api_key": "SK" + "1" * 32,
        "api_secret": "fixture-secret",
        "sender_id": "+12025550123",
        "twilio_account_sid": "AC" + "2" * 32,
        "twilio_allowed_regions": ["US"],
        **changes,
    }


def twilio_config(**changes):
    values = twilio_values(**changes)
    values["twilio_allowed_regions"] = frozenset(values["twilio_allowed_regions"])
    return SMSSettings(True, "twilio", **values)


def production_registry(*, sms=None, email=None, retained=None, legacy_pins=None):
    return build_registry(
        mode="production",
        project_root=Path("/example-private"),
        sms=sms or twilio_config(),
        email=email or EmailSettings(False, SMTP_EMAIL_BACKEND, Path(".")),
        retained=[] if retained is None else retained,
        legacy_pins={} if legacy_pins is None else legacy_pins,
    )


def test_default_and_retained_bind_distinct_profiles_and_explicit_legacy_pins(settings):
    settings.SMS_ENABLED = True
    previous = production_registry().defaults["sms"]
    current = twilio_config(sender_id="+12025550124")
    retained = [{"provider": "twilio-sms", "settings": twilio_values()}]
    registry = production_registry(sms=current, retained=retained)
    new = registry.default(
        "sms", CapabilityRequest("+12025550123", template="phone_login", locale="fa")
    )
    assert new.route != previous.route
    assert isinstance(registry.resolve(previous.route).adapter(), TwilioSMSProvider)
    assert registry.resolve(previous.route).adapter().config.sender_id == previous.config.sender_id
    assert (
        registry.resolve(previous.route).adapter().config.api_secret == previous.config.api_secret
    )
    assert (
        registry.default("sms", CapabilityRequest()).adapter().config.sender_id == current.sender_id
    )
    with pytest.raises(ProviderUnavailable):
        registry.resolve("twilio-sms")
    with pytest.raises(ProviderUnavailable):
        registry.resolve(previous.route, channel="email")
    registry = production_registry(
        sms=current, retained=retained, legacy_pins={"twilio-sms": previous.route}
    )
    assert registry.resolve("twilio-sms").route == previous.route
    settings.SMS_ENABLED = False
    with pytest.raises(ProviderUnavailable):
        registry.resolve(previous.route)


@pytest.mark.parametrize(
    "changes",
    [
        {"twilio_account_sid": "AC" + "3" * 32},
        {"api_key": "SK" + "4" * 32},
        {"twilio_principal_id": "separate-messaging-principal"},
        {"sender_id": "+12025550124"},
        {"twilio_allowed_regions": ["US", "DE"]},
    ],
)
def test_sms_operational_identity_changes_route(changes):
    original = production_registry().defaults["sms"]
    changed = production_registry(sms=twilio_config(**changes)).defaults["sms"]
    assert original.route != changed.route
    assert len(changed.route) <= 48


@pytest.mark.parametrize(
    "changes",
    [
        {"host": "other.example.org"},
        {"port": 465},
        {"username": "different-principal"},
        {"from_address": "other@example.org"},
        {"use_tls": False, "use_ssl": True},
    ],
)
def test_email_operational_identity_changes_route(changes):
    config = EmailSettings(
        True,
        SMTP_EMAIL_BACKEND,
        Path("."),
        host="smtp.example.org",
        username="fixture-principal",
        password="fixture-secret",
        use_tls=True,
        from_address="sender@example.org",
    )
    original = production_registry(email=config).defaults["email"]
    changed = production_registry(email=replace(config, **changes)).defaults["email"]
    assert original.route != changed.route
    assert isinstance(changed.adapter(), DjangoEmailProvider)


def test_same_identity_credential_rotation_and_timeout_preserve_route():
    original = production_registry(
        sms=twilio_config(twilio_principal_id="verified-messaging-principal")
    ).defaults["sms"]
    config = replace(
        original.config, api_key="SK" + "4" * 32, api_secret="different-secret", timeout=1
    )
    rotated = production_registry(sms=config).defaults["sms"]
    assert original.route == rotated.route
    assert rotated.adapter().config.api_secret == "different-secret"
    assert "different-secret" not in repr(rotated.config) + repr(rotated)
    key_bound = production_registry(sms=twilio_config(api_secret="different-secret", timeout=1))
    assert key_bound.defaults["sms"].route == production_registry().defaults["sms"].route
    email = EmailSettings(
        True,
        SMTP_EMAIL_BACKEND,
        Path("."),
        host="smtp.example.org",
        username="fixture-principal",
        password="fixture-secret",
        use_tls=True,
        from_address="sender@example.org",
    )
    assert production_registry(email=email).defaults["email"].route == (
        production_registry(email=replace(email, password="rotated", timeout=2))
        .defaults["email"]
        .route
    )


@pytest.mark.parametrize(
    "raw",
    [
        '["never-print-this"',
        '[{"provider":"never-print-this","settings":{}}]',
        '[{"provider":"twilio-sms","settings":{"typo":"never-print-this"}}]',
        '[{"provider":"smtp-email","provider":"never-print-this","settings":{}}]',
    ],
)
def test_retained_configuration_errors_never_echo_json(raw, monkeypatch, tmp_path):
    monkeypatch.setenv("NOTIFICATIONS_RETAINED_PROFILES", raw)
    with pytest.raises(ImproperlyConfigured) as error:
        load_provider_registry(environ.Env(), mode="production", project_root=tmp_path)
    assert "never-print-this" not in str(error.value)
    assert error.value.__cause__ is None


def test_reject_duplicate_and_unverified_legacy_bindings():
    route = production_registry().defaults["sms"].route
    with pytest.raises(ImproperlyConfigured, match="Duplicate provider"):
        production_registry(retained=[{"provider": "twilio-sms", "settings": twilio_values()}])
    for pin in ({"test-email": route}, {"twilio-sms": "twilio-sms"}, {"twilio-sms": "unknown"}):
        with pytest.raises(ImproperlyConfigured, match="Invalid legacy"):
            production_registry(legacy_pins=pin)
    with pytest.raises(ImproperlyConfigured, match="unsafe"):
        production_registry(retained=[{"provider": "fake-sms", "settings": {}}])


@pytest.mark.parametrize(
    "capability",
    [
        CapabilityRequest(region="IR"),
        CapabilityRequest(recipient="+989121234567"),
        CapabilityRequest(recipient="+12025550123", template="unknown"),
        CapabilityRequest(recipient="+12025550123", template="phone_login", locale="unknown"),
        CapabilityRequest(recipient="+12025550123", template="phone_login", approved_sms=True),
    ],
)
def test_rejects_unsupported_actual_destination_and_message_capability(settings, capability):
    settings.SMS_ENABLED = True
    with pytest.raises(ProviderUnavailable):
        production_registry().default("sms", capability)


def test_environment_selection_with_legacy_aliases_and_safe_test_adapters(
    monkeypatch, tmp_path, settings
):
    from apps.notifications.provider_settings import LOCMEM_EMAIL_BACKEND

    monkeypatch.setenv("EMAIL_PROVIDER", "locmem")
    monkeypatch.setenv("EMAIL_BACKEND", LOCMEM_EMAIL_BACKEND)
    settings.SMS_ENABLED = settings.EMAIL_ENABLED = True
    registry = load_provider_registry(environ.Env(), mode="test", project_root=tmp_path)
    assert isinstance(
        registry.default("sms", CapabilityRequest(region="IR")).adapter(), FakeSMSProvider
    )
    assert isinstance(registry.default("email", CapabilityRequest()).adapter(), DjangoEmailProvider)
    monkeypatch.setenv("EMAIL_PROVIDER", "smtp")
    with pytest.raises(ImproperlyConfigured, match="disagree"):
        load_provider_registry(environ.Env(), mode="test", project_root=tmp_path)


def test_adapter_preparation_cannot_replace_the_logical_recipient(settings):
    from apps.notifications.contracts import OtpMessageContext
    from apps.notifications.rendering import render_sms

    profile = settings.NOTIFICATION_PROVIDERS.defaults["sms"]
    registration = replace(
        FAMILY_REGISTRATIONS["fake-sms"],
        prepare=lambda config, message, context: replace(message, destination="+12025550124"),
    )
    configured = configured_profile(registration, profile.config, mode="test")
    message = render_sms(
        delivery_id=None,
        destination="+12025550123",
        template="phone_login",
        locale="en",
        app_name="ServiceFlow",
        code="123456",
        expiration_minutes=5,
    )
    with pytest.raises(ProviderUnavailable):
        configured.prepare_message(message, OtpMessageContext("123456", 5))


def test_resolving_a_profile_does_not_construct_a_transport(settings):
    settings.SMS_ENABLED = True
    registry = production_registry()
    profile = registry.defaults["sms"]
    build = Mock()
    registration = replace(profile.registration, build=build)
    configured = configured_profile(registration, profile.config, mode="production")
    registry = replace(registry, profiles={profile.route: configured})
    with pytest.raises(ProviderUnavailable):
        registry.resolve("twilio-sms")
    assert registry.resolve(profile.route) == configured
    build.assert_not_called()
    configured.adapter()
    build.assert_called_once_with(profile.config)


def test_account_phone_recovery_options_require_iranian_capability(settings):
    from apps.accounts.services.password_recovery import options

    settings.NOTIFICATION_PROVIDERS = production_registry()
    settings.SMS_ENABLED = True
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = True
    settings.ACCOUNTS_PHONE_RECOVERY_ENABLED = True
    assert options()["phone_available"] is False
