import re
from hmac import compare_digest
from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.accounts.services.authentication import lock_public_session
from apps.accounts.services.owner_identity import approved_revision
from apps.accounts.site_owner import is_site_owner

from .models import (
    Membership,
    MemberStatus,
    PayoutStatus,
    Role,
    Tenant,
    TenantLegalDetails,
    TenantPayoutAccount,
    TenantPayoutReviewAudit,
    TenantStatus,
)
from .services import TenantError, fail

User = get_user_model()
PERMISSION = "tenants.review_payout_account"
REASONS = {"insufficient_evidence", "account_mismatch", "resubmit"}
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


@sensitive_variables()
def normalize_sheba(value):
    if not isinstance(value, str) or len(value) > 64:
        fail("payout_sheba_invalid", 400)
    value = value.translate(DIGITS).replace(" ", "").upper()
    if not re.fullmatch(r"IR[0-9]{24}", value) or int(f"{value[4:]}1827{value[2:4]}") % 97 != 1:
        fail("payout_sheba_invalid", 400)
    return value


def _key(key_id):
    secret = settings.TENANT_PAYOUT_KEYS.get(key_id)
    if not isinstance(secret, bytes) or len(secret) != 32:
        fail("payout_unavailable", 503)
    return secret


def _associated_data(row):
    return (
        f"serviceflow.tenant-payout.v1:{row.pk}:{row.owner_id}:"
        f"{row.membership_id}:{row.identity_revision}:{row.submission_revision}:{row.key_id}"
    ).encode("ascii")


@sensitive_variables()
def _seal(row, sheba):
    row.key_id = settings.TENANT_PAYOUT_ACTIVE_KEY_ID
    row.nonce = token_bytes(12)
    row.ciphertext = AESGCM(_key(row.key_id)).encrypt(
        row.nonce, sheba.encode("ascii"), _associated_data(row)
    )


@sensitive_variables()
def _open(row):
    try:
        if row.envelope_version != 1:
            fail("payout_unavailable", 503)
        result = AESGCM(_key(row.key_id)).decrypt(
            bytes(row.nonce), bytes(row.ciphertext), _associated_data(row)
        )
        return result.decode("ascii")
    except InvalidTag, ValueError, UnicodeError:
        fail("payout_unavailable", 503)


def _members(tenant_id):
    return Membership.objects.filter(
        tenant_id=tenant_id, role=Role.OWNER, status=MemberStatus.ACTIVE
    )


def _allowed(tenant):
    return tenant.status not in (TenantStatus.ARCHIVED, TenantStatus.SUSPENDED) and (
        TenantLegalDetails.objects.filter(
            tenant=tenant, legal_type=TenantLegalDetails.Type.NATURAL_PERSON
        ).exists()
    )


def _effective(tenant, row):
    if not row:
        return "NOT_SUBMITTED"
    if (
        not _allowed(tenant)
        or not _members(tenant.pk)
        .filter(pk=row.membership_id, user_id=row.owner_id, user__is_active=True)
        .exists()
        or approved_revision(row.owner_id) != row.identity_revision
    ):
        return "REQUIRES_REVERIFICATION"
    return row.status


def status_for_owner(tenant, owner_id):
    row = TenantPayoutAccount.objects.filter(tenant=tenant).first()
    if row and row.owner_id != owner_id:
        return "REQUIRES_REVERIFICATION"
    status = _effective(tenant, row)
    # A missing retired key prevents manipulation and future eligibility.
    if status == PayoutStatus.VERIFIED:
        try:
            _open(row)
        except TenantError:
            return "REQUIRES_REVERIFICATION"
    return status


@sensitive_variables()
def projection(tenant, row):
    status = _effective(tenant, row)
    return {
        "status": status,
        "revision": row.revision if row else 0,
        "masked_sheba": "IR••••" + _open(row)[-4:] if row else None,
        "submitted_at": row.submitted_at if row else None,
        "reviewed_at": row.reviewed_at if row else None,
        "decision_reason": row.decision_reason if row else "",
        "submission_enabled": settings.TENANT_PAYOUT_COLLECTION_ENABLED and _allowed(tenant),
    }


def read(request, tenant_id):
    if not _members(tenant_id).filter(user_id=request.user.pk).exists():
        fail("not_found", 404)
    tenant = Tenant.objects.get(pk=tenant_id)
    current = TenantPayoutAccount.objects.filter(tenant=tenant).first()
    if current and current.owner_id != request.user.pk:
        # Keep the new owner able to replace the submission without revealing old bank data.
        safe = projection(tenant, None)
        return {**safe, "status": "REQUIRES_REVERIFICATION", "revision": current.revision}
    return projection(tenant, current)


@transaction.atomic
@sensitive_variables()
def submit(request, tenant_id, revision, value):
    actor = lock_public_session(request)
    identity_revision = approved_revision(actor.pk, locked=True)
    tenant = Tenant.objects.select_for_update().filter(pk=tenant_id).first()
    membership = _members(tenant_id).select_for_update().filter(user_id=actor.pk).first()
    if tenant is None or membership is None:
        fail("not_found", 404)
    if not settings.TENANT_PAYOUT_COLLECTION_ENABLED or not _allowed(tenant):
        fail("payout_unavailable", 503)
    if identity_revision is None:
        fail("payout_identity_required")
    sheba = normalize_sheba(value)
    row = TenantPayoutAccount.objects.select_for_update().filter(tenant=tenant).first()
    if revision != (row.revision if row else 0):
        fail("stale_revision", 412)
    if (
        row
        and row.owner_id == actor.pk
        and row.membership_id == membership.pk
        and row.identity_revision == identity_revision
        and row.status != PayoutStatus.REJECTED
        and compare_digest(_open(row), sheba)
    ):
        return projection(tenant, row)
    now = timezone.now()
    row = row or TenantPayoutAccount(tenant=tenant, created_at=now)
    row.owner, row.membership = actor, membership
    row.identity_revision, row.revision = identity_revision, revision + 1
    row.submission_revision = row.revision
    row.status, row.submitted_at = PayoutStatus.PENDING, now
    row.reviewer, row.reviewed_at, row.decision_reason = None, None, ""
    _seal(row, sheba)
    row.save()
    return projection(tenant, row)


def reviewer_allowed(actor):
    return is_site_owner(actor) and actor.has_perm(PERMISSION)


@transaction.atomic
@sensitive_variables()
def review(
    reviewer, tenant_id, revision, decision, reason="", evidence_sheba="", *, authorize=None
):
    snapshot = TenantPayoutAccount.objects.filter(pk=tenant_id).values("owner_id").first()
    if snapshot is None:
        fail("not_found", 404)
    users = {
        row.pk: row
        for row in User.objects.select_for_update()
        .filter(pk__in=(reviewer.pk, snapshot["owner_id"]))
        .order_by("pk")
    }
    reviewer = users.get(reviewer.pk)
    if reviewer is None or not reviewer_allowed(reviewer) or reviewer.pk == snapshot["owner_id"]:
        fail("forbidden", 403)
    if authorize is not None:
        authorize(reviewer)
    identity_revision = approved_revision(snapshot["owner_id"], locked=True)
    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    membership = _members(tenant_id).select_for_update().first()
    row = TenantPayoutAccount.objects.select_for_update().get(pk=tenant_id)
    if row.revision != revision or row.owner_id != snapshot["owner_id"]:
        fail("stale_revision", 412)
    if (
        row.status != PayoutStatus.PENDING
        or not _allowed(tenant)
        or not membership
        or membership.pk != row.membership_id
        or identity_revision != row.identity_revision
        or not users[row.owner_id].is_active
    ):
        fail("wallet_invalid_state")
    if decision == PayoutStatus.VERIFIED and not reason:
        if not compare_digest(normalize_sheba(evidence_sheba), _open(row)):
            fail("payout_evidence_mismatch", 400)
    elif decision != PayoutStatus.REJECTED or reason not in REASONS or evidence_sheba:
        fail("validation_error", 400)
    row.status, row.reviewer, row.reviewed_at, row.decision_reason = (
        decision,
        reviewer,
        timezone.now(),
        reason,
    )
    row.revision += 1
    row.save(update_fields=("status", "reviewer", "reviewed_at", "decision_reason", "revision"))
    TenantPayoutReviewAudit.objects.create(
        account=row,
        reviewer=reviewer,
        submission_revision=row.submission_revision,
        recorded_at=row.reviewed_at,
        decision=row.status,
        reason=reason,
    )
    return row
