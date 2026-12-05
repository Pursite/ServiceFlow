"""Platform authorization and scoped elevation over the existing Accounts session."""

from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from .models import (
    ChallengePurpose,
    PlatformSupportGrant,
    PlatformSupportGrantEvent,
    SupportGrantStatus,
    User,
)
from .security.recovery import fence_epoch
from .services.authentication import (
    NONCE,
    audit,
    authorize_action,
    lock_public_session,
    public_user,
)
from .services.challenges import context_for, issue_permit, queue, receipt, use_code
from .services.errors import AccountError
from .site_owner import is_site_owner

COOKIE = "serviceflow_support"
COOKIE_PATH = "/api/v1/support/"
SESSION_SECONDS = 900


def now_db():
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def eligible(actor):
    return (
        public_user(actor)
        and actor.has_permanent_email
        and actor.has_verified_email
        and actor.has_usable_password()
    )


@sensitive_variables()
@transaction.atomic
def set_grant(actor, user_id, status, password, *, expected=None, authorize=None):
    users = {
        user.pk: user
        for user in User.objects.select_for_update()
        .filter(pk__in={actor.pk, user_id})
        .order_by("pk")
    }
    owner, target = users.get(actor.pk), users.get(user_id)
    if not is_site_owner(owner) or not constant_time_compare(
        owner.get_session_auth_hash(), actor.get_session_auth_hash()
    ):
        raise PermissionDenied
    if authorize is not None:
        authorize(owner)
    if not check_password(password, owner.password):
        raise AccountError("invalid_credentials", 403)
    if target is None or status not in SupportGrantStatus.values:
        raise AccountError("validation_error", 400)
    if status == SupportGrantStatus.ACTIVE and not eligible(target):
        raise AccountError("invalid_transition", 409)
    current = PlatformSupportGrant.objects.select_for_update().filter(pk=target.pk).first()
    if expected is not None and expected != (current.revision if current else 0):
        raise AccountError("stale_revision", 412)
    previous = current.status if current else ""
    if status == previous:
        return current
    if (current is None and status != SupportGrantStatus.ACTIVE) or (
        previous == SupportGrantStatus.REVOKED and status == SupportGrantStatus.DISABLED
    ):
        raise AccountError("invalid_transition", 409)
    now = now_db()
    if current is None:
        current = PlatformSupportGrant.objects.create(user=target, status=status, updated_at=now)
    else:
        current.status, current.updated_at = status, now
        current.revision += 1
        current.save(update_fields=["status", "updated_at", "revision"])
    PlatformSupportGrantEvent.objects.create(
        grant=current,
        actor=owner,
        revision=current.revision,
        previous_status=previous,
        status=status,
        occurred_at=now,
        correlation_id=uuid4(),
    )
    return current


def active_grant(actor, *, lock=False):
    if not settings.PLATFORM_SUPPORT_ENABLED or not eligible(actor):
        raise PermissionDenied
    rows = PlatformSupportGrant.objects
    if lock:
        # Serialize grant changes while allowing assignment-history foreign key checks.
        rows = rows.select_for_update(no_key=True)
    grant = rows.filter(pk=actor.pk, status=SupportGrantStatus.ACTIVE).first()
    if grant is None:
        raise PermissionDenied
    return grant


def _public_binding(request):
    return salted_hmac(
        "serviceflow.support.public-session.v1",
        f"{request.session.session_key}:{request.session.get(NONCE)}",
        algorithm="sha256",
    ).hexdigest()


@sensitive_variables()
def start(request, password):
    actor = request.user
    grant = active_grant(actor)
    authorize_action(request, f"support-otp:{actor.pk}", sensitive=True)
    if not check_password(password, actor.password):
        audit(actor, "support_password_rejected", "support_elevation", outcome="denied")
        raise AccountError("invalid_credentials", 403)
    locale = request.LANGUAGE_CODE
    expected = context_for(
        request,
        ChallengePurpose.SUPPORT_ELEVATION,
        actor.email,
        user_id=actor.pk,
        security_version=actor.security_version,
        support_grant_revision=grant.revision,
        locale=locale,
    )
    permit = issue_permit(request, expected)
    with transaction.atomic(durable=True):
        fence_epoch(permit.epoch)
        current = lock_public_session(request)
        locked_grant = active_grant(current, lock=True)
        if locked_grant.revision != grant.revision or current.email != actor.email:
            raise PermissionDenied
        return receipt(queue(permit, expected, current.email, locale))


@sensitive_variables()
def verify(request, challenge_id, code):
    actor = request.user
    active_grant(actor)
    expected = context_for(request, ChallengePurpose.SUPPORT_ELEVATION, actor.email)

    def complete(context, _):
        current = lock_public_session(request)
        locked_grant = active_grant(current, lock=True)
        if locked_grant.revision != context.support_grant_revision or current.email != actor.email:
            raise PermissionDenied
        key = request.COOKIES.get(COOKIE, "")
        if key and len(key) <= 40:
            old = SessionStore(key).load()
            if old.get("support_user") == current.pk and old.get(
                "public_binding"
            ) == _public_binding(request):
                SessionStore(key).delete()
        session = SessionStore()
        expires = now_db() + timedelta(seconds=SESSION_SECONDS)
        session.update(
            {
                "support_user": current.pk,
                "security_version": current.security_version,
                "grant_revision": locked_grant.revision,
                "public_binding": _public_binding(request),
            }
        )
        session.set_expiry(expires)
        session.create()
        audit(current, "support_elevated", "support_elevation")
        return current.pk, (session.session_key, expires)

    return use_code(
        request,
        expected,
        challenge_id,
        code,
        complete,
        actor_id=actor.pk,
        actor_version=actor.security_version,
    )


def require_session(request):
    """Call inside a short transaction, before acquiring any Ticket lock."""
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '3s'")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
    actor = lock_public_session(request)
    grant = active_grant(actor, lock=True)
    key = request.COOKIES.get(COOKIE, "")
    if not key or len(key) > 40:
        raise PermissionDenied
    row = Session.objects.select_for_update().filter(session_key=key).first()
    if row is None or row.expire_date <= now_db():
        raise PermissionDenied
    stored = row.get_decoded()
    if (
        stored.get("support_user") != actor.pk
        or stored.get("security_version") != actor.security_version
        or stored.get("grant_revision") != grant.revision
        or not constant_time_compare(stored.get("public_binding", ""), _public_binding(request))
    ):
        raise PermissionDenied
    return actor, grant, row


def end_session(request):
    """Clear the bound elevation even when its grant has since been revoked."""
    key = request.COOKIES.get(COOKIE, "")
    if not key or len(key) > 40:
        return
    with transaction.atomic():
        actor = lock_public_session(request)
        row = Session.objects.select_for_update().filter(pk=key).first()
        if row is not None:
            data = row.get_decoded()
            if data.get("support_user") == actor.pk and constant_time_compare(
                data.get("public_binding", ""), _public_binding(request)
            ):
                row.delete()
