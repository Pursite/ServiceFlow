"""Validated payment profiles. Credentials are read only in a verifier process."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from .adapters import fake, zarinpal

NAME = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
CONTROLLED_DATABASE = "serviceflow_test_payments"
REGISTRY = {
    "zarinpal-v4": (zarinpal.CAPABILITIES, zarinpal.ZarinPalV4Gateway),
    "fake": (fake.CAPABILITIES, fake.FakeGateway),
}


def digest(parts):
    return hashlib.sha256(
        json.dumps(parts, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Profile:
    provider: str
    merchant: str
    sandbox: bool

    @property
    def namespace(self):
        return digest(("merchant-v1", self.provider, self.merchant, self.sandbox))

    @property
    def capabilities(self):
        return REGISTRY[self.provider][0]

    @property
    def token(self):
        origin = zarinpal.SANDBOX_ORIGIN if self.sandbox else zarinpal.ORIGIN
        return "v1-" + digest(
            (
                self.namespace,
                origin if self.provider != "fake" else "local",
                self.capabilities.unit,
                "create-v1",
            )
        )

    def redirect(self, authority, intent_id):
        if self.provider == "fake":
            return f"/app/payments/{intent_id}"
        origin = zarinpal.SANDBOX_ORIGIN if self.sandbox else zarinpal.ORIGIN
        if not zarinpal.AUTHORITY.fullmatch(authority) or authority[0] != (
            "S" if self.sandbox else "A"
        ):
            return None
        return f"{origin}/pg/StartPay/{authority}"


@dataclass(frozen=True)
class Configuration:
    enabled: bool = False
    live: bool = False
    checkout: bool = False
    verifier: bool = False
    public_origin: str = ""
    timeout: int = 10
    default: Profile | None = None
    profiles: dict = field(default_factory=dict)
    credentials: dict = field(default_factory=dict, repr=False)
    callback_keys: dict = field(default_factory=dict, repr=False)

    def gateway(self, token):
        if not self.verifier:
            return None
        profile = self.profiles.get(token)
        if not profile:
            return None
        if profile.provider == "fake":
            return fake.FakeGateway() if synthetic_target() else None
        merchant = self.credentials.get(profile.merchant)
        if not merchant:
            return None
        if profile.sandbox:
            # Sandbox evidence requires the same database isolation as Fake Gateway.
            if not synthetic_target():
                return None
        elif not (self.live and settings.PRODUCTION):
            return None
        return zarinpal.ZarinPalV4Gateway(merchant, sandbox=profile.sandbox, timeout=self.timeout)


def load(env, *, mode):
    try:
        enabled = env.bool("PAYMENTS_ENABLED", default=False)
        live = env.bool("PAYMENTS_LIVE_ENABLED", default=False)
        checkout = env.bool("PAYMENTS_BOOKING_CHECKOUT_ENABLED", default=False)
        verifier = env.bool("PAYMENTS_VERIFICATION_PROCESS", default=False)
        origin = env.str("PAYMENTS_PUBLIC_ORIGIN", default="")
        timeout = env.int("PAYMENT_TIMEOUT_SECONDS", default=10)
        default_name = env.str("PAYMENTS_DEFAULT_PROFILE", default="")
        definitions = json.loads(env.str("PAYMENTS_GATEWAY_PROFILES", default="{}"))
        injected = json.loads(env.str("PAYMENTS_GATEWAY_CREDENTIALS", default="") or "{}")
        keys = json.loads(env.str("PAYMENTS_CALLBACK_KEYS", default="") or "{}")
        if any(
            not isinstance(value, dict) or len(value) > 8 for value in (definitions, injected, keys)
        ):
            raise ValueError
        if not 1 <= timeout <= 10 or (live and mode != "production") or (injected and not verifier):
            raise ValueError
        profiles = {}
        for name, row in definitions.items():
            provider, merchant, sandbox = (
                row["provider"],
                row["merchant_fingerprint"],
                row["sandbox"],
            )
            if (
                set(row) != {"provider", "merchant_fingerprint", "sandbox"}
                or not NAME.fullmatch(name)
                or provider not in REGISTRY
                or not DIGEST.fullmatch(merchant)
                or type(sandbox) is not bool
                or (provider == "fake" and mode != "test")
                or (mode == "production" and sandbox)
            ):
                raise ValueError
            profiles[name] = Profile(provider, merchant, sandbox)
        for fingerprint, merchant in injected.items():
            canonical = str(UUID(merchant))
            if (
                canonical != merchant
                or hashlib.sha256(merchant.encode()).hexdigest() != fingerprint
            ):
                raise ValueError
        for key_id, value in keys.items():
            if not NAME.fullmatch(key_id) or not re.fullmatch(r"[a-f0-9]{64}", value):
                raise ValueError
        default = profiles.get(default_name)
        parts = urlsplit(origin)
        if origin and (
            origin != f"{parts.scheme}://{parts.netloc}"
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.scheme not in ({"https"} if mode == "production" else {"http", "https"})
            or (mode == "production" and parts.hostname not in env.list("ALLOWED_HOSTS"))
        ):
            raise ValueError
        if (default_name and not default) or (enabled and (not default or not origin or not keys)):
            raise ValueError
        if mode == "production" and (enabled or checkout) and not live:
            raise ValueError
        if checkout and not enabled:
            raise ValueError
        by_token = {profile.token: profile for profile in profiles.values()}
        if len(by_token) != len(profiles):
            raise ValueError
        return Configuration(
            enabled,
            live,
            checkout,
            verifier,
            origin,
            timeout,
            default,
            MappingProxyType(by_token),
            MappingProxyType(injected),
            MappingProxyType(keys),
        )
    except TypeError, ValueError, KeyError, AttributeError, ImproperlyConfigured:
        raise ImproperlyConfigured("Invalid payment configuration.") from None


def config():
    return settings.PAYMENTS


def synthetic_target(database=None):
    target = database or settings.DATABASES["default"]
    return (
        settings.TESTING
        and not settings.PRODUCTION
        and target["NAME"] == CONTROLLED_DATABASE
        and target["USER"] == CONTROLLED_DATABASE
        and target["HOST"] in ("localhost", "127.0.0.1", "::1")
    )


def checkout_enabled():
    current = config()
    return (
        current.enabled
        and current.checkout
        and ((current.live and settings.PRODUCTION) or synthetic_target())
    )
