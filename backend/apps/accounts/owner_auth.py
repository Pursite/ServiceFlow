"""The configured owner's Backoffice factor and independent database session."""

from datetime import timedelta
from secrets import token_bytes

import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from .models import OwnerAuthenticator, User
from .services.authentication import audit
from .services.errors import AccountError
from .site_owner import is_site_owner
from .support import now_db

COOKIE = "serviceflow_backoffice_owner"
COOKIE_PATH = "/api/v1/backoffice/owner/"
SESSION_SECONDS = 900
DUMMY_PASSWORD = make_password(None)


def available():
    return (
        settings.BACKOFFICE_OWNER_ENABLED
        and settings.SITE_OWNER_USER_ID
        and settings.ACCOUNTS_REDIS_SECURITY_ENABLED
        and settings.BACKOFFICE_TOTP_ACTIVE_KEY_ID in settings.BACKOFFICE_TOTP_KEYS
    )


def current_owner(*, lock=False):
    users = User.objects.select_for_update() if lock else User.objects
    owner = users.filter(pk=settings.SITE_OWNER_USER_ID).first()
    if not is_site_owner(owner) or not owner.has_usable_password():
        raise PermissionDenied
    return owner


def _associated_data(factor):
    return f"serviceflow.backoffice.totp.v1:{factor.owner_id}:{factor.generation}:{factor.key_id}".encode()


@sensitive_variables()
def seal(factor, seed):
    factor.key_id = settings.BACKOFFICE_TOTP_ACTIVE_KEY_ID
    key = settings.BACKOFFICE_TOTP_KEYS.get(factor.key_id)
    if not key:
        raise AccountError("security_unavailable", 503)
    factor.nonce = token_bytes(12)
    factor.ciphertext = AESGCM(key).encrypt(
        factor.nonce, seed.encode("ascii"), _associated_data(factor)
    )


@sensitive_variables()
def open_factor(factor):
    try:
        key = settings.BACKOFFICE_TOTP_KEYS[factor.key_id]
        return (
            AESGCM(key)
            .decrypt(bytes(factor.nonce), bytes(factor.ciphertext), _associated_data(factor))
            .decode("ascii")
        )
    except InvalidTag, KeyError, ValueError:
        raise AccountError("security_unavailable", 503) from None


@sensitive_variables()
def matched_step(seed, code, now):
    try:
        return pyotp.TOTP(seed, digits=6, interval=30).verify_and_get_timecode(
            code, for_time=now, valid_window=1
        )
    except pyotp.exceptions.OTPVerificationError:
        raise AccountError("invalid_credentials", 403) from None


@sensitive_variables()
def redeem(factor, password, code, owner):
    if not check_password(password, owner.password):
        raise AccountError("invalid_credentials", 403)
    step = matched_step(open_factor(factor), code, now_db())
    if step <= factor.last_step:
        raise AccountError("owner_code_reused", 409)
    factor.last_step = step
    factor.save(update_fields=["last_step"])


def _factor(owner, *, lock=False):
    rows = OwnerAuthenticator.objects.select_for_update() if lock else OwnerAuthenticator.objects
    factor = rows.filter(owner=owner).first()
    if factor is None or factor.key_id not in settings.BACKOFFICE_TOTP_KEYS:
        raise PermissionDenied
    return factor


def _session(request, *, lock=False):
    key = request.COOKIES.get(COOKIE, "")
    if not key or len(key) > 40:
        return None
    rows = Session.objects.select_for_update() if lock else Session.objects
    return rows.filter(pk=key).first()


def require_session(request, *, owner=None, lock=False):
    if not available():
        raise PermissionDenied
    owner = current_owner(lock=lock) if owner is None else owner
    if not is_site_owner(owner):
        raise PermissionDenied
    factor = _factor(owner, lock=lock)
    open_factor(factor)
    row = _session(request, lock=lock)
    data = row.get_decoded() if row is not None else {}
    if (
        row is None
        or row.expire_date <= now_db()
        or data.get("backoffice_owner") != owner.pk
        or data.get("security_version") != owner.security_version
        or data.get("factor_generation") != factor.generation
        or not constant_time_compare(data.get("auth_hash", ""), owner.get_session_auth_hash())
    ):
        raise PermissionDenied
    return owner, factor, row


@sensitive_variables()
def fresh(request, owner, credentials):
    """Call after taking the domain's existing preceding locks."""
    owner, factor, _ = require_session(request, owner=owner, lock=True)
    redeem(factor, credentials["password"], credentials["code"], owner)
    audit(owner, "backoffice_owner_reauthenticated", "backoffice")


@sensitive_variables()
@transaction.atomic
def login(request, username, password, code):
    if not available():
        raise PermissionDenied
    owner = current_owner(lock=True)
    if username != owner.get_username():
        check_password(password, DUMMY_PASSWORD)
        raise AccountError("invalid_credentials", 403)
    factor = _factor(owner, lock=True)
    redeem(factor, password, code, owner)
    old = _session(request, lock=True)
    if old is not None and old.get_decoded().get("backoffice_owner") == owner.pk:
        old.delete()
    session = SessionStore()
    expires = now_db() + timedelta(seconds=SESSION_SECONDS)
    session.update(
        {
            "backoffice_owner": owner.pk,
            "security_version": owner.security_version,
            "auth_hash": owner.get_session_auth_hash(),
            "factor_generation": factor.generation,
        }
    )
    session.set_expiry(expires)
    session.create()
    audit(owner, "backoffice_owner_login", "backoffice")
    return owner, session.session_key, expires


@transaction.atomic
def logout(request):
    row = _session(request, lock=True)
    if (
        row is not None
        and settings.SITE_OWNER_USER_ID
        and row.get_decoded().get("backoffice_owner") == settings.SITE_OWNER_USER_ID
    ):
        row.delete()


@sensitive_variables()
@transaction.atomic
def enroll(owner_id, password, seed, code, *, replace):
    owner = current_owner(lock=True)
    if owner.pk != owner_id or not check_password(password, owner.password):
        raise AccountError("invalid_credentials", 403)
    factor = OwnerAuthenticator.objects.select_for_update().filter(owner=owner).first()
    if bool(factor) != replace:
        raise AccountError("invalid_transition", 409)
    now = now_db()
    if factor is None:
        factor = OwnerAuthenticator(owner=owner)
    else:
        factor.generation += 1
    factor.enrolled_at = now
    factor.last_step = matched_step(seed, code, now)
    seal(factor, seed)
    factor.save()
    audit(
        owner,
        "backoffice_factor_replaced" if replace else "backoffice_factor_enrolled",
        "backoffice",
    )


@sensitive_variables()
@transaction.atomic
def rotate_key():
    owner = current_owner(lock=True)
    factor = _factor(owner, lock=True)
    if factor.key_id != settings.BACKOFFICE_TOTP_ACTIVE_KEY_ID:
        seal(factor, open_factor(factor))
        factor.save(update_fields=["key_id", "nonce", "ciphertext"])
        audit(owner, "backoffice_factor_key_rotated", "backoffice")
