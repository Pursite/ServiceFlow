"""Code-owned adapter registrations and configuration-bound delivery routes."""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from .adapters.email import DjangoEmailProvider
from .adapters.fake import FakeSMSProvider
from .adapters.twilio import TwilioSMSProvider, supports_destination
from .contracts import (
    BOOKING_TEMPLATE,
    FINANCIAL_TEMPLATE,
    INVITATION_TEMPLATES,
    PAYMENT_TEMPLATE,
    EmailTemplate,
    ProviderUnavailable,
    SMSTemplate,
)
from .provider_settings import (
    EMAIL_BACKENDS,
    EmailSettings,
    SMSSettings,
    _validate_email,
    _validate_twilio,
    retained_email,
    retained_fake_sms,
    retained_twilio,
)

type Config = SMSSettings | EmailSettings
type ChannelName = Literal["sms", "email"]

LOGICAL_TEMPLATES = {
    "sms": {*SMSTemplate, *INVITATION_TEMPLATES, BOOKING_TEMPLATE},
    "email": {*EmailTemplate, BOOKING_TEMPLATE, FINANCIAL_TEMPLATE, PAYMENT_TEMPLATE},
}


@dataclass(frozen=True)
class CapabilityRequest:
    recipient: str | None = None
    region: str | None = None
    template: str | None = None
    locale: str | None = None
    approved_sms: bool = False


@dataclass(frozen=True)
class Registration:
    family: str
    channel: ChannelName
    modes: frozenset[str]
    build: Callable
    load_retained: Callable
    validate: Callable
    identity: Callable
    supports: Callable | None = None
    prepare: Callable | None = None


@dataclass(frozen=True, repr=False)
class ProviderProfile:
    registration: Registration
    config: Config
    route: str

    def supports(self, request: CapabilityRequest) -> bool:
        check = self.registration.supports
        if (
            (request.locale is not None and request.locale not in {"en", "fa"})
            or (
                request.template is not None
                and request.template not in LOGICAL_TEMPLATES[self.registration.channel]
            )
            or (request.approved_sms and self.registration.prepare is None)
        ):
            return False
        return check is None or check(self.config, request)

    def prepare_message(self, message, context):
        prepare = self.registration.prepare
        if prepare is None:
            return message
        result = prepare(self.config, message, context)
        if type(result) is not type(message) or (
            result.delivery_id,
            result.destination,
            result.template,
            result.locale,
        ) != (message.delivery_id, message.destination, message.template, message.locale):
            raise ProviderUnavailable()
        return result

    def adapter(self):
        return self.registration.build(self.config)


@dataclass(frozen=True, repr=False)
class ProviderRegistry:
    defaults: Mapping[str, ProviderProfile]
    profiles: Mapping[str, ProviderProfile]
    legacy_pins: Mapping[str, str]

    def default(self, channel, request: CapabilityRequest) -> ProviderProfile:
        profile = self.defaults.get(channel)
        if profile is None or not _enabled(channel) or not profile.supports(request):
            raise ProviderUnavailable()
        return profile

    def resolve(self, route, *, channel=None, request=None) -> ProviderProfile:
        profile = self.profiles.get(self.legacy_pins.get(route, route))
        if (
            profile is None
            or not _enabled(profile.registration.channel)
            or (channel is not None and channel != profile.registration.channel)
            or (request is not None and not profile.supports(request))
        ):
            raise ProviderUnavailable()
        return profile


def _enabled(channel):
    return {"sms": settings.SMS_ENABLED, "email": settings.EMAIL_ENABLED}.get(channel, False)


def _email_identity(config):
    if config.backend == EMAIL_BACKENDS["smtp"]:
        return [
            config.host.lower(),
            config.port,
            config.username,
            config.from_address,
            config.use_tls,
            config.use_ssl,
        ]
    if config.backend == EMAIL_BACKENDS["file"]:
        return [str(config.file_path), config.from_address]
    return [config.from_address]


def _twilio_identity(config):
    principal = (
        ["operator-verified", config.twilio_principal_id]
        if config.twilio_principal_id
        else ["key-sid", config.api_key]
    )
    return [
        config.api_base_url,
        config.twilio_account_sid,
        principal,
        config.sender_id,
        sorted(config.twilio_allowed_regions),
    ]


def _twilio_capability(config, request):
    return supports_destination(config, request.recipient, region=request.region)


def _twilio_validate(config, *, mode):
    _validate_twilio(config)


def _fake_validate(config, *, mode):
    return None


def _fake_adapter(config):
    return FakeSMSProvider()


_SMS = {
    "fake": Registration(
        "fake-sms",
        "sms",
        frozenset({"development", "test"}),
        _fake_adapter,
        retained_fake_sms,
        _fake_validate,
        lambda config: [],
    ),
    "twilio": Registration(
        "twilio-sms",
        "sms",
        frozenset({"production"}),
        TwilioSMSProvider,
        retained_twilio,
        _twilio_validate,
        _twilio_identity,
        _twilio_capability,
    ),
}
_EMAIL = {
    backend: Registration(
        family,
        "email",
        frozenset({mode}),
        DjangoEmailProvider,
        partial(retained_email, backend=backend),
        _validate_email,
        _email_identity,
    )
    for family, mode, backend in (
        ("file-email", "development", EMAIL_BACKENDS["file"]),
        ("test-email", "test", EMAIL_BACKENDS["locmem"]),
        ("smtp-email", "production", EMAIL_BACKENDS["smtp"]),
    )
}
SMS_REGISTRATIONS = MappingProxyType(_SMS)
EMAIL_REGISTRATIONS = MappingProxyType(_EMAIL)
FAMILY_REGISTRATIONS = MappingProxyType(
    {entry.family: entry for entry in (*_SMS.values(), *_EMAIL.values())}
)


def configured_profile(registration: Registration, config: Config, *, mode) -> ProviderProfile:
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,14}", registration.family):
        raise ImproperlyConfigured("Provider family is invalid.")
    if mode not in registration.modes:
        raise ImproperlyConfigured("Provider is unsafe for this environment.")
    registration.validate(config, mode=mode)
    identity = json.dumps(
        ["serviceflow.notification.route.v1", registration.family, registration.identity(config)],
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    route = f"{registration.family}:{sha256(identity.encode()).hexdigest()[:32]}"
    if len(route) > 48:
        raise ImproperlyConfigured("Provider route exceeds the supported field length.")
    return ProviderProfile(registration, config, route)


def build_registry(*, mode, project_root: Path, sms, email, retained, legacy_pins):
    if not isinstance(retained, list) or len(retained) > 8:
        raise ImproperlyConfigured("Invalid NOTIFICATIONS_RETAINED_PROFILES setting.")
    if not isinstance(legacy_pins, dict):
        raise ImproperlyConfigured("Invalid NOTIFICATIONS_LEGACY_ROUTE_PINS setting.")
    defaults = {}
    profiles = {}
    counts = {"sms": 0, "email": 0}
    for registration, config in (
        (SMS_REGISTRATIONS.get(sms.provider), sms),
        (EMAIL_REGISTRATIONS.get(email.backend), email),
    ):
        if config.enabled:
            if registration is None:
                raise ImproperlyConfigured(
                    "Enabled delivery channel requires a registered provider."
                )
            profile = configured_profile(registration, config, mode=mode)
            defaults[registration.channel] = profile
            profiles[profile.route] = profile
    for item in retained:
        if (
            not isinstance(item, dict)
            or set(item) != {"provider", "settings"}
            or not isinstance(item["provider"], str)
        ):
            raise ImproperlyConfigured("Invalid retained provider entry.")
        registration = FAMILY_REGISTRATIONS.get(item["provider"])
        if registration is None or mode not in registration.modes:
            raise ImproperlyConfigured(
                "Retained provider is unregistered or unsafe for this environment."
            )
        counts[registration.channel] += 1
        if counts[registration.channel] > 4:
            raise ImproperlyConfigured("Too many retained profiles for a delivery channel.")
        config = registration.load_retained(item["settings"], project_root=project_root)
        profile = configured_profile(registration, config, mode=mode)
        if profile.route in profiles:
            raise ImproperlyConfigured("Duplicate provider configuration identity.")
        profiles[profile.route] = profile
    for bare, pinned in legacy_pins.items():
        profile = profiles.get(pinned) if isinstance(pinned, str) else None
        if profile is None or bare != profile.registration.family:
            raise ImproperlyConfigured("Invalid legacy provider route pin.")
    return ProviderRegistry(
        MappingProxyType(defaults), MappingProxyType(profiles), MappingProxyType(legacy_pins.copy())
    )


def current_registry() -> ProviderRegistry:
    return settings.NOTIFICATION_PROVIDERS


def provider_for_route(route, *, channel=None, request=None):
    return current_registry().resolve(route, channel=channel, request=request).adapter()
