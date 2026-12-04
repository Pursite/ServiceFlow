"""Atomic Redis operations for Accounts Security. Verification data never contains a raw OTP."""

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from uuid import UUID, uuid4

from redis.exceptions import RedisError

MAX_RATE_WINDOW_SECONDS = 3600
GLOBAL_ADMISSIONS_PER_HOUR = 10_000
LUA_ROOT = Path(__file__).with_name("lua")


class SecurityUnavailable(Exception):
    def __init__(self):
        super().__init__("Accounts Security is temporarily unavailable.")


class RateLimited(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after
        super().__init__("The security operation is rate limited.")


class ResendUnavailable(Exception):
    def __init__(self):
        super().__init__("The previous OTP challenge is no longer eligible for resend.")


class Operation(StrEnum):
    ISSUE = "issue"
    VERIFY = "verify"
    PASSWORD = "password"


def _require_digest(digest):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("A fixed-length security digest is required.")


@dataclass(frozen=True)
class Epoch:
    id: UUID
    run_id: str

    @property
    def marker(self):
        return f"{self.id.hex}:{self.run_id}"


@dataclass(frozen=True)
class RateLimit:
    scope: str
    digest: str = field(repr=False)
    limit: int
    window_seconds: int
    cooldown_seconds: int = 0

    def __post_init__(self):
        _require_digest(self.digest)
        if (
            not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", self.scope)
            or not 1 <= self.limit <= GLOBAL_ADMISSIONS_PER_HOUR
            or not 0 <= self.cooldown_seconds <= self.window_seconds <= MAX_RATE_WINDOW_SECONDS
            or self.window_seconds < 1
        ):
            raise ValueError("Invalid rate limit.")

    @property
    def dimension(self):
        return f"{self.scope}:{self.digest}"


@dataclass(frozen=True)
class Permit:
    id: UUID
    epoch: Epoch
    operation: Operation
    binding: str = field(repr=False)
    admitted_ms: int
    dimensions: tuple[str, ...] = field(repr=False)

    @property
    def token(self):
        return f"{self.operation}:{self.binding}"


@dataclass(frozen=True)
class OtpContext:
    purpose: str
    destination_digest: str = field(repr=False)
    session_digest: str = field(repr=False)
    user_id: int | None = None
    security_version: int | None = None
    reservation_expires_ms: int | None = None
    phone_revision: int | None = None
    resend_deadline_ms: int | None = None
    proof_purpose: str | None = None
    locale: str | None = None
    support_grant_revision: int | None = None

    def __post_init__(self):
        _require_digest(self.destination_digest)
        _require_digest(self.session_digest)
        if not re.fullmatch(r"[a-z_]{1,24}", self.purpose):
            raise ValueError("Invalid OTP purpose.")
        if self.proof_purpose not in (None, "change_phone", "change_email", "set_password"):
            raise ValueError("Invalid reauthentication purpose.")
        if self.proof_purpose is not None and self.purpose != "reauth_phone":
            raise ValueError("Only a phone reauthentication can bind a proof purpose.")
        if self.locale not in (None, "en", "fa"):
            raise ValueError("Invalid OTP locale.")
        for value in (
            self.user_id,
            self.security_version,
            self.reservation_expires_ms,
            self.phone_revision,
            self.resend_deadline_ms,
            self.support_grant_revision,
        ):
            if value is not None and (type(value) is not int or not 0 <= value < 2**63):
                raise ValueError("Invalid OTP context.")

    @property
    def scope(self):
        value = (self.purpose, self.destination_digest, self.session_digest)
        return hashlib.sha256(json.dumps(value).encode()).hexdigest()

    @property
    def binding(self):
        values = asdict(self)
        if self.proof_purpose is None:
            del values["proof_purpose"]  # Preserve existing OTP bindings.
        if self.locale is None:
            del values["locale"]
        if self.support_grant_revision is None:
            del values["support_grant_revision"]
        return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def generate_otp():
    return f"{secrets.randbelow(1_000_000):06d}"


def otp_digest(key, challenge_id, context, code):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("Expected six ASCII digits.")
    return hmac.digest(
        key, f"otp-v1:{challenge_id.hex}:{context.binding}:{code}".encode(), "sha256"
    ).hex()


def otp_fingerprint(key, context, code):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("Expected six ASCII digits.")
    return hmac.digest(key, f"otp-fingerprint-v1:{context.scope}:{code}".encode(), "sha256").hex()


class SecurityRepository:
    def __init__(self, client, *, prefix="serviceflow:security:v1"):
        self.client = client
        self.prefix = prefix
        self.ready_key = f"{prefix}:ready"
        self.rebuild_key = f"{prefix}:rebuilding"
        self.scripts = {}

    def _call(self, name, keys, args):
        try:
            if name not in self.scripts:
                self.scripts[name] = self.client.register_script(
                    (LUA_ROOT / f"{name}.lua").read_text(encoding="utf-8")
                )
            result = self.scripts[name](keys=keys, args=args)
        except RedisError:
            raise SecurityUnavailable() from None
        outcome = result[0] if isinstance(result, list) else result
        if outcome == "unavailable":
            raise SecurityUnavailable()
        return result

    def _key(self, epoch, kind, value):
        return f"{self.prefix}:{epoch.id.hex}:{kind}:{value}"

    def probe(self):
        try:
            with self.client.pipeline(transaction=False) as pipe:
                identity, marker = pipe.info("server").get(self.ready_key).execute()
            return identity["run_id"], marker
        except RedisError, KeyError, TypeError:
            raise SecurityUnavailable() from None

    def reserve(self, epoch, operation, binding, limits):
        operation = Operation(operation)
        _require_digest(binding)
        rules = (*limits, RateLimit("global", "0" * 64, GLOBAL_ADMISSIONS_PER_HOUR, 3600))
        dimensions = tuple(rule.dimension for rule in rules)
        if len(rules) > 24 or len(set(dimensions)) != len(dimensions):
            raise ValueError("Invalid security rate dimensions.")
        request_id = uuid4()
        keys = [
            self.ready_key,
            self._key(epoch, "permit", request_id.hex),
            *(self._key(epoch, "rate", dimension) for dimension in dimensions),
        ]
        args = [epoch.marker, operation, binding, request_id.hex]
        for rule in rules:
            args.extend((rule.limit, rule.window_seconds * 1000, rule.cooldown_seconds * 1000))
        outcome, value = self._call("reserve", keys, args)
        if outcome == "limited":
            raise RateLimited(value)
        return Permit(request_id, epoch, operation, binding, value, dimensions)

    def confirm(self, permit):
        """Only the admission service calls this after confirming the SQL commit."""
        self._permit_action("confirm", permit)

    def take_password_permit(self, permit):
        if permit.operation != Operation.PASSWORD:
            raise ValueError("Expected a password permit.")
        self._permit_action("take", permit)

    def _permit_action(self, action, permit):
        self._call(
            "permit",
            [self.ready_key, self._key(permit.epoch, "permit", permit.id.hex)],
            [permit.epoch.marker, action, permit.token],
        )

    def prepare(
        self,
        permit,
        challenge_id,
        delivery_id,
        context,
        *,
        digest,
        fingerprint,
        key_id,
        ttl_seconds,
        resend_of=None,
    ):
        _require_digest(digest)
        _require_digest(fingerprint)
        if (
            permit.operation != Operation.ISSUE
            or permit.binding != context.scope
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", key_id)
            or not 1 <= ttl_seconds <= 300
        ):
            raise ValueError("Invalid OTP preparation.")
        epoch = permit.epoch
        context_data = asdict(context)
        if context.support_grant_revision is None:
            del context_data["support_grant_revision"]
        payload = json.dumps(
            {
                "id": challenge_id.hex,
                "delivery_id": delivery_id.hex,
                "context": json.dumps(context_data),
                "binding": context.binding,
                "digest": digest,
                "fingerprint": fingerprint,
                "key_id": key_id,
                "attempts": 0,
                "state": "pending",
            }
        )
        keys = [
            self.ready_key,
            self._key(epoch, "permit", permit.id.hex),
            self._key(epoch, "challenge", challenge_id.hex),
            self._key(epoch, "pending", context.scope),
            self._key(epoch, "recent-code", context.scope),
        ]
        if resend_of is not None:
            keys.extend(
                [
                    self._key(epoch, "challenge", resend_of.hex),
                    self._key(epoch, "active", context.scope),
                ]
            )
        result = self._call(
            "prepare",
            keys,
            [epoch.marker, context.scope, payload, ttl_seconds * 1000],
        )
        if result[0] == "resend_unavailable":
            raise ResendUnavailable()
        return result[1] if result[0] == "prepared" else None

    def challenge_context(self, epoch, challenge_id):
        """Internal metadata for deriving a candidate digest or dispatch eligibility."""
        try:
            with self.client.pipeline(transaction=False) as pipe:
                marker, payload = (
                    pipe.get(self.ready_key)
                    .get(self._key(epoch, "challenge", challenge_id.hex))
                    .execute()
                )
            if marker != epoch.marker:
                raise SecurityUnavailable()
            if payload is None:
                return None
            challenge = json.loads(payload)
            return OtpContext(**json.loads(challenge["context"])), challenge["key_id"]
        except RedisError, KeyError, TypeError, ValueError:
            raise SecurityUnavailable() from None

    def activate_committed(self, epoch, challenge_id, delivery_id, context, *, minimum_seconds=0):
        """The caller supplies a committed outbox row and its matching Redis context."""
        return (
            self._call(
                "activate",
                [self.ready_key, *self._challenge_keys(epoch, challenge_id, context.scope)],
                [epoch.marker, delivery_id.hex, minimum_seconds * 1000, context.binding],
            )
            == "active"
        )

    def verify_and_consume(self, permit, challenge_id, context, digest):
        _require_digest(digest)
        if permit.operation != Operation.VERIFY or permit.binding != context.scope:
            raise ValueError("Invalid OTP verification permit.")
        epoch = permit.epoch
        return (
            self._call(
                "verify_and_consume",
                [
                    self.ready_key,
                    self._key(epoch, "permit", permit.id.hex),
                    self._key(epoch, "challenge", challenge_id.hex),
                    self._key(epoch, "active", context.scope),
                ],
                [epoch.marker, context.scope, context.binding, digest],
            )
            == "consumed"
        )

    def revoke(self, epoch, challenge_id, context):
        self._call(
            "revoke",
            [self.ready_key, *self._challenge_keys(epoch, challenge_id, context.scope)],
            [epoch.marker, challenge_id.hex],
        )

    def _challenge_keys(self, epoch, challenge_id, scope):
        return (
            self._key(epoch, "challenge", challenge_id.hex),
            self._key(epoch, "pending", scope),
            self._key(epoch, "active", scope),
        )

    def begin_rebuild(self, epoch):
        try:
            with self.client.pipeline() as pipe:
                pipe.delete(self.ready_key).set(self.rebuild_key, epoch.marker, ex=30).execute()
        except RedisError:
            raise SecurityUnavailable() from None

    def replay_admissions(self, epoch, rows):
        # Batch per dimension, using stable event IDs so replay never adds a duplicate count.
        by_dimension = {}
        for request_id, admitted_ms, dimensions in rows:
            for dimension in dimensions:
                if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}:[0-9a-f]{64}", dimension):
                    raise SecurityUnavailable()
                by_dimension.setdefault(dimension, []).extend((admitted_ms, request_id))
        # All pairs for one bucket are applied atomically, and each call verifies the boot marker.
        if not by_dimension:
            return
        try:
            name = "rebuild_batch"
            if name not in self.scripts:
                self.scripts[name] = self.client.register_script(
                    (LUA_ROOT / f"{name}.lua").read_text(encoding="utf-8")
                )
            with self.client.pipeline(transaction=False) as pipe:
                for dimension, pairs in by_dimension.items():
                    self.scripts[name](
                        keys=[self.rebuild_key, self._key(epoch, "rate", dimension)],
                        args=[epoch.marker, *pairs],
                        client=pipe,
                    )
                if any(result != "replayed" for result in pipe.execute()):
                    raise SecurityUnavailable()
        except RedisError:
            raise SecurityUnavailable() from None

    def publish_rebuild(self, epoch):
        self._call("rebuild", [self.rebuild_key, self.ready_key], [epoch.marker])
