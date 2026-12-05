"""The configured owner's Backoffice credentials and independent database session."""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from .models import User
from .services.authentication import audit
from .services.errors import AccountError
from .site_owner import is_site_owner
from .support import now_db

COOKIE = "serviceflow_backoffice_owner"
COOKIE_PATH = "/api/v1/backoffice/owner/"
SESSION_SECONDS = 900
SESSION_VERSION = 2
DUMMY_PASSWORD = make_password(None)


def available():
    return (
        settings.BACKOFFICE_OWNER_ENABLED
        and settings.SITE_OWNER_USER_ID
        and settings.ACCOUNTS_REDIS_SECURITY_ENABLED
    )


def current_owner(*, lock=False):
    users = User.objects.select_for_update() if lock else User.objects
    owner = users.filter(pk=settings.SITE_OWNER_USER_ID).first()
    if not is_site_owner(owner) or not owner.has_usable_password():
        raise PermissionDenied
    return owner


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
    if not is_site_owner(owner) or not owner.has_usable_password():
        raise PermissionDenied
    row = _session(request, lock=lock)
    data = row.get_decoded() if row is not None else {}
    if (
        row is None
        or row.expire_date <= now_db()
        or data.get("backoffice_owner") != owner.pk
        or data.get("security_version") != owner.security_version
        or data.get("backoffice_owner_version") != SESSION_VERSION
        or not constant_time_compare(data.get("auth_hash", ""), owner.get_session_auth_hash())
    ):
        raise PermissionDenied
    return owner, row


@sensitive_variables()
def fresh(request, owner, credentials):
    """Call after taking the domain's existing preceding locks."""
    owner, _ = require_session(request, owner=owner, lock=True)
    if not check_password(credentials["password"], owner.password):
        raise AccountError("invalid_credentials", 403)
    audit(owner, "backoffice_owner_reauthenticated", "backoffice")


@sensitive_variables()
@transaction.atomic
def login(request, username, password):
    if not available():
        raise PermissionDenied
    owner = current_owner(lock=True)
    if username != owner.get_username():
        check_password(password, DUMMY_PASSWORD)
        raise AccountError("invalid_credentials", 403)
    if not check_password(password, owner.password):
        raise AccountError("invalid_credentials", 403)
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
            "backoffice_owner_version": SESSION_VERSION,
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
