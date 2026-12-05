"""Private submission and review of an owner's self-reported details."""

from hmac import compare_digest
from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.accounts.models import OwnerIdentity, SecurityAuditEvent, User
from apps.accounts.site_owner import is_site_owner

from .authentication import lock_public_session
from .errors import AccountError

REVIEW_PERMISSION = "accounts.review_owner_identity"
REASONS = {"incomplete", "inconsistent", "resubmit"}


def active_owner_memberships(user_id):
    from apps.tenants.models import Membership, MemberStatus, Role, TenantStatus

    return Membership.objects.filter(
        user_id=user_id, role=Role.OWNER, status=MemberStatus.ACTIVE
    ).exclude(tenant__status=TenantStatus.ARCHIVED)


def require_owner(user_id):
    if not active_owner_memberships(user_id).exists():
        raise AccountError("forbidden", 403)


def reviewer_allowed(user):
    return is_site_owner(user) and user.has_perm(REVIEW_PERMISSION)


def key_for(key_id):
    key = settings.OWNER_IDENTITY_KEYS.get(key_id)
    if not isinstance(key, bytes) or len(key) != 32:
        raise AccountError("owner_identity_unavailable", 503)
    return key


def associated_data(user_id, key_id):
    return f"serviceflow.owner-identity.v1:{user_id}:{key_id}".encode("ascii")


@sensitive_variables()
def encrypt_value(user_id, value):
    key_id = settings.OWNER_IDENTITY_ACTIVE_KEY_ID
    nonce = token_bytes(12)
    ciphertext = AESGCM(key_for(key_id)).encrypt(
        nonce, value.encode("ascii"), associated_data(user_id, key_id)
    )
    return {"key_id": key_id, "nonce": nonce, "ciphertext": ciphertext}


@sensitive_variables()
def decrypt_value(row):
    if row.envelope_version != 1 or len(row.nonce) != 12 or len(row.ciphertext) != 26:
        raise AccountError("owner_identity_unavailable", 503)
    try:
        return (
            AESGCM(key_for(row.key_id))
            .decrypt(
                bytes(row.nonce), bytes(row.ciphertext), associated_data(row.user_id, row.key_id)
            )
            .decode("ascii")
        )
    except InvalidTag, UnicodeError, ValueError:
        raise AccountError("owner_identity_unavailable", 503) from None


def security_audit(event, subject, outcome="", *, request_id=None):
    SecurityAuditEvent.objects.create(
        event=event,
        user_id=subject,
        outcome=outcome,
        request_id=request_id,
        purpose="owner_identity",
    )


@sensitive_variables()
def projection(user, row):
    return {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "masked_national_id": "••••••" + decrypt_value(row)[-4:] if row else None,
        "status": row.status if row else "NOT_SUBMITTED",
        "revision": row.revision if row else 0,
        "submitted_at": row.submitted_at if row else None,
        "reviewed_at": row.reviewed_at if row else None,
        "decision_reason": row.decision_reason if row else "",
        "collection_enabled": settings.OWNER_IDENTITY_COLLECTION_ENABLED,
    }


def invalidate_publications(user):
    from apps.tenants.models import Tenant, TenantStatus
    from apps.tenants.services import save_workspace

    owned = active_owner_memberships(user.pk).values("tenant_id")
    for tenant in (
        Tenant.objects.select_for_update()
        .filter(pk__in=owned, status__in=(TenantStatus.APPROVED, TenantStatus.PENDING_REVIEW))
        .order_by("pk")
    ):
        save_workspace(tenant, user, "owner_identity_changed", public=True)


@transaction.atomic
@sensitive_variables()
def submit(request, revision, *, first_name, last_name, national_id):
    if not settings.OWNER_IDENTITY_COLLECTION_ENABLED:
        raise AccountError("owner_identity_unavailable", 503)
    user = lock_public_session(request)
    require_owner(user.pk)
    row = OwnerIdentity.objects.select_for_update().filter(user=user).first()
    if revision != (row.revision if row else 0):
        raise AccountError("stale_revision", 412)
    if row and row.status in (OwnerIdentity.Status.PENDING_REVIEW, OwnerIdentity.Status.APPROVED):
        if (user.first_name, user.last_name) == (first_name, last_name) and compare_digest(
            decrypt_value(row), national_id
        ):
            return projection(user, row)
    now = timezone.now()
    if row and (now - row.submitted_at).total_seconds() < 30:
        from apps.accounts.security.repository import RateLimited

        raise RateLimited(30)
    user.first_name, user.last_name = first_name, last_name
    user.save(update_fields=("first_name", "last_name"))
    row, _ = OwnerIdentity.objects.update_or_create(
        user=user,
        defaults={
            **encrypt_value(user.pk, national_id),
            "revision": revision + 1,
            "status": OwnerIdentity.Status.PENDING_REVIEW,
            "submitted_at": now,
            "reviewer": None,
            "reviewed_at": None,
            "decision_reason": "",
        },
    )
    invalidate_publications(user)
    security_audit("owner_identity_submitted", user.pk)
    return projection(user, row)


def invalidate_changed_names(user):
    row = OwnerIdentity.objects.select_for_update().filter(user=user).first()
    if row is None or row.status == OwnerIdentity.Status.REQUIRES_RESUBMISSION:
        return
    row.status = OwnerIdentity.Status.REQUIRES_RESUBMISSION
    row.revision += 1
    row.save(update_fields=("status", "revision"))
    invalidate_publications(user)
    security_audit("owner_identity_invalidated", user.pk)


def reviewer_projection(reviewer, row):
    if not reviewer_allowed(reviewer):
        raise AccountError("forbidden", 403)
    result = projection(row.user, row)
    audit_review(reviewer, row, "view")
    return result


def audit_review(reviewer, row, outcome):
    from apps.accounts.models import OwnerIdentityReviewAudit

    OwnerIdentityReviewAudit.objects.create(
        actor=reviewer, owner_id=row.user_id, revision=row.revision, outcome=outcome
    )


@transaction.atomic
def review(reviewer, user_id, revision, decision, reason="", *, authorize=None):
    actors = {
        user.pk: user
        for user in User.objects.select_for_update()
        .filter(pk__in=(reviewer.pk, user_id))
        .order_by("pk")
    }
    reviewer = actors.get(reviewer.pk)
    if reviewer is None or not reviewer_allowed(reviewer):
        raise AccountError("forbidden", 403)
    if authorize is not None:
        authorize(reviewer)
    row = OwnerIdentity.objects.select_for_update().filter(user_id=user_id).first()
    if row is None:
        raise AccountError("not_found", 404)
    if row.revision != revision:
        raise AccountError("stale_revision", 412)
    if row.status != OwnerIdentity.Status.PENDING_REVIEW:
        raise AccountError("invalid_transition", 409)
    if decision == "approve" and not reason:
        decrypt_value(row)
        row.status = OwnerIdentity.Status.APPROVED
    elif decision == "reject" and reason in REASONS:
        row.status = OwnerIdentity.Status.REJECTED
    else:
        raise AccountError("validation_error")
    row.reviewer, row.reviewed_at, row.decision_reason = reviewer, timezone.now(), reason
    row.revision += 1
    row.save(update_fields=("reviewer", "reviewed_at", "decision_reason", "revision", "status"))
    audit_review(reviewer, row, decision)
    return row


def approved_revision(user_id, *, locked=False):
    """Expose the current approved revision without releasing national identity data."""
    rows = OwnerIdentity.objects.filter(user_id=user_id, status=OwnerIdentity.Status.APPROVED)
    if locked:
        rows = rows.select_for_update()
    return rows.values_list("revision", flat=True).first()
