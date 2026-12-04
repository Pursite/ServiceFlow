import hashlib
import hmac
import secrets

from django.conf import settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.contrib.sessions.models import Session
from django.db import transaction
from django.db.models import Q
from django.middleware.csrf import rotate_token
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ..auth_backends import BACKEND
from ..models import SecurityAuditEvent, User
from ..security.recovery import admit, security_repository
from ..security.repository import Operation, RateLimit, SecurityUnavailable
from .errors import AccountError

NONCE = "accounts_nonce"
ASSURANCE = "accounts_assurance"
FLOWS = "accounts_flows"


def public_user(user):
    return (
        user is not None
        and user.is_authenticated
        and user.is_active
        and not user.is_staff
        and not user.is_superuser
        and user.retired_at is None
        and (
            user.has_verified_email
            or user.has_verified_phone
            or (user.has_permanent_email and user.has_usable_password())
        )
    )


def public_users():
    """Accounts eligible for the public application, independent of a stored session."""
    return User.objects.filter(
        is_active=True, is_staff=False, is_superuser=False, retired_at__isnull=True
    ).filter(
        Q(email__isnull=False, email_verified_at__isnull=False)
        | Q(phone_number__isnull=False, phone_verified_at__isnull=False)
        | (
            Q(email__isnull=False, email_confirmation_expires_at__isnull=True)
            & ~Q(password__startswith=UNUSABLE_PASSWORD_PREFIX)
        )
    )


def digest(label, value):
    if not settings.RATE_LIMIT_HMAC_KEY:
        raise SecurityUnavailable()
    return hmac.digest(
        settings.RATE_LIMIT_HMAC_KEY, f"accounts-api-v1:{label}:{value}".encode(), "sha256"
    ).hex()


def bootstrap_session(request):
    if NONCE not in request.session:
        request.session[NONCE] = secrets.token_hex(32)
        request.session.save()


def session_binding(request, flow_id=""):
    nonce = request.session.get(NONCE)
    if not nonce:
        raise AccountError("session_changed", 409)
    return digest("session", f"{nonce}:{flow_id}")


def admission(request, operation, binding, destination, purpose=""):
    address = digest("address", request.META.get("REMOTE_ADDR") or "unknown")
    session = session_binding(request)
    if operation == Operation.ISSUE:
        rules = [
            RateLimit("api-issue-destination", destination, 5, 3600),
            RateLimit(f"issue-{purpose}", destination, 5, 3600, 60),
            RateLimit("api-issue-session", session, 10, 3600),
            RateLimit("api-issue-address", address, 30, 3600),
        ]
    else:
        label = "verify" if operation == Operation.VERIFY else purpose or "password"
        limit = 15 if operation == Operation.VERIFY else 10
        rules = [
            RateLimit(f"api-{label}-destination", destination, limit, 900),
            RateLimit(f"api-{label}-session", session, 10 if label == "sensitive" else 15, 900),
            RateLimit(f"api-{label}-address", address, 30, 900),
        ]
    repository = security_repository()
    return repository, admit(repository, operation, binding, rules)


def authorize_action(request, identity, *, sensitive=False):
    binding = digest("actor", identity)
    repository, permit = admission(
        request, Operation.PASSWORD, binding, binding, "sensitive" if sensitive else "password"
    )
    repository.take_password_permit(permit)


@sensitive_variables()
def login_with_email(request, email, password):
    authorize_action(request, email)
    user = authenticate(request, email=email, password=password)
    if not public_user(user):
        raise AccountError("invalid_credentials")
    establish_session(request, user, event="email_login")
    return user


def check_snapshot(current, snapshot):
    if (
        not public_user(current)
        or current.security_version != snapshot.security_version
        or not hmac.compare_digest(current.password, snapshot.password)
    ):
        raise AccountError("session_changed", 409)


def lock_actor(snapshot):
    user = User.objects.select_for_update().filter(pk=snapshot.pk).first()
    check_snapshot(user, snapshot)
    return user


def _lock_session(request):
    key = request.session.session_key
    stored = (
        Session.objects.select_for_update().filter(pk=key, expire_date__gt=timezone.now()).first()
    )
    data = stored.get_decoded() if stored else {}
    nonce = request.session.get(NONCE)
    if not nonce or data.get(NONCE) != nonce:
        raise AccountError("session_changed", 409)
    return stored, data


def establish_session(request, verified, *, event=None):
    with transaction.atomic(durable=True):
        user = lock_actor(verified)
        _lock_session(request)
        if event:
            audit(user, event)
        login(request, verified, backend=BACKEND)
        request.session.pop(FLOWS, None)
        request.session[NONCE] = secrets.token_hex(32)
        request.session[ASSURANCE] = "full"
        request.session.save()


def refresh_session(request, user):
    with transaction.atomic(durable=True):
        lock_actor(user)
        _lock_session(request)
        update_session_auth_hash(request, user)
        request.session[NONCE] = secrets.token_hex(32)
        request.session.save()
        rotate_token(request)


def logout_session(request):
    logout(request)
    rotate_token(request)


def audit(user, event, purpose="", *, outcome="success"):
    SecurityAuditEvent.objects.create(user=user, event=event, outcome=outcome, purpose=purpose)


def advance_security(user, fields=()):
    user.security_version += 1
    user.save(update_fields=[*fields, "security_version"])


def logout_all_sessions(request):
    authorize_action(request, request.user.pk, sensitive=True)
    with transaction.atomic(durable=True):
        user = lock_actor(request.user)
        advance_security(user)
        audit(user, "logout_all")
    logout_session(request)


def ownership_lock_id(email):
    return int.from_bytes(
        hashlib.sha256(f"accounts-email-lock:{email}".encode()).digest()[:8], "big", signed=True
    )


def lock_public_session(request, *, other_users=()):
    """Recheck the authenticated actor and stored session inside a domain transaction."""
    ids = {request.user.pk, *other_users}
    locked = {
        user.pk: user for user in User.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    }
    actor = locked.get(request.user.pk)
    check_snapshot(actor, request.user)
    _, stored = _lock_session(request)
    if stored.get(ASSURANCE) != "full":
        raise AccountError("session_changed", 409)
    return actor
