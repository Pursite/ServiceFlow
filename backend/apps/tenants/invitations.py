from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.security.redemption import lock_phone_ownership, phone_revision
from apps.accounts.services.authentication import lock_public_session, public_user

from .models import (
    DeliveryStatus,
    Invitation,
    InvitationDeliveryIntent,
    InvitationStatus,
    Membership,
    MemberStatus,
    Mode,
    Role,
    StaffProfile,
    Tenant,
    TenantStatus,
)
from .services import audit, authorized, fail, finish_receipt, receipt

LIVE = (DeliveryStatus.AWAITING, DeliveryStatus.QUEUED)
RESEND_COOLDOWN = timedelta(minutes=10)


def inviter_allows(member, role):
    return (
        member.status == MemberStatus.ACTIVE
        and public_user(member.user)
        and (member.role == Role.OWNER or (member.role == Role.MANAGER and role == Role.EMPLOYEE))
    )


def managed_invitations(tenant, member):
    rows = Invitation.objects.filter(tenant=tenant)
    if member.role == Role.MANAGER:
        rows = rows.filter(requested_role=Role.EMPLOYEE)
    return rows


def can_accept(tenant):
    return bool(
        tenant.registration_completed_at
        and tenant.mode == Mode.TEAM
        and tenant.status not in (TenantStatus.SUSPENDED, TenantStatus.ARCHIVED)
    )


def current_recipient(phone):
    return User.objects.filter(phone_number=phone, phone_verified_at__isnull=False).first()


def eligible_recipient(invitation, user, revision):
    if not public_user(user) or not user.has_verified_phone:
        return False
    if invitation.bound_recipient_id:
        return (
            invitation.bound_recipient_id == user.pk
            and invitation.issued_phone_revision == revision
        )
    return (
        revision == invitation.issued_phone_revision + 1
        and user.phone_verified_at >= invitation.created_at
    )


def resolve_invitation(invitation, status, actor=None, *, accepted=None):
    invitation.status = status
    invitation.resolved_at = timezone.now()
    invitation.destination_phone = None
    invitation.accepted_membership = accepted
    if status in (InvitationStatus.ACCEPTED, InvitationStatus.DECLINED):
        invitation.consumed_by = actor
    invitation.save(
        update_fields=[
            "status",
            "resolved_at",
            "destination_phone",
            "accepted_membership",
            "consumed_by",
            "updated_at",
        ]
    )
    invitation.delivery_intents.filter(status=DeliveryStatus.AWAITING).update(
        status=DeliveryStatus.EXPIRED
        if status == InvitationStatus.EXPIRED
        else DeliveryStatus.CANCELLED,
        finished_at=invitation.resolved_at,
        updated_at=invitation.resolved_at,
    )
    audit(
        invitation.tenant,
        actor,
        "invitation_" + status.lower(),
        target=invitation.pk,
        role=invitation.requested_role,
    )


def issue_allowed(tenant, member, role):
    if not inviter_allows(member, role):
        fail("forbidden", 403)
    if tenant.mode != Mode.TEAM or not tenant.name:
        fail("invalid_transition")


def check_limits(tenant, actor, digests):
    now = timezone.now()
    day = now - timedelta(days=1)
    intents = InvitationDeliveryIntent.objects
    if (
        intents.filter(requested_by=actor, created_at__gte=now - timedelta(hours=1)).count()
        + len(digests)
        > 50
    ):
        fail("invitation_rate_limited", 429, retry_after=3600)
    if intents.filter(invitation__tenant=tenant, created_at__gte=day).count() + len(digests) > 100:
        fail("invitation_rate_limited", 429, retry_after=86400)
    for digest in digests:
        if intents.filter(invitation__destination_digest=digest, created_at__gte=day).count() >= 4:
            fail("invitation_rate_limited", 429, retry_after=86400)


@transaction.atomic
def create_invitations(request, tenant_id, key, items):
    keys = lock_phone_ownership(*(item["phone"] for item in items))
    with authorized(request, tenant_id) as (tenant, member, actor):
        for item in items:
            issue_allowed(tenant, member, item["role"])
        row, replay = receipt(actor, "invite_batch", key, [tenant_id, items], tenant=tenant)
        if replay:
            rows = managed_invitations(tenant, member).in_bulk(row.result_ids)
            if len(rows) != len(row.result_ids):
                fail("idempotency_result_unavailable")
            return [
                rows[item_id] for item_id in map(Invitation._meta.pk.to_python, row.result_ids)
            ], True

        now = timezone.now()
        existing = {
            row.destination_digest: row
            for row in tenant.invitations.select_for_update().filter(
                status=InvitationStatus.PENDING,
                destination_digest__in=keys.values(),
            )
        }
        new_items = []
        for item in items:
            digest = keys[item["phone"]]
            pending = existing.get(digest)
            if pending and pending.expires_at <= now:
                resolve_invitation(pending, InvitationStatus.EXPIRED)
                del existing[digest]
                pending = None
            if pending and pending.requested_role != item["role"]:
                fail("invitation_conflict")
            if not pending:
                new_items.append(item)
        check_limits(tenant, actor, [keys[item["phone"]] for item in new_items])
        for item in new_items:
            phone = item["phone"]
            digest = keys[phone]
            invitation = Invitation.objects.create(
                tenant=tenant,
                inviter=member,
                requested_role=item["role"],
                locale=item["locale"],
                destination_phone=phone,
                destination_tail=phone[-2:],
                destination_digest=digest,
                issued_phone_revision=phone_revision(digest),
                bound_recipient=current_recipient(phone),
                expires_at=now + timedelta(days=7),
            )
            InvitationDeliveryIntent.objects.create(invitation=invitation, requested_by=actor)
            audit(tenant, actor, "invitation_created", target=invitation.pk, role=item["role"])
            existing[digest] = invitation
        result = [existing[keys[item["phone"]]] for item in items]
        finish_receipt(row, *(invitation.pk for invitation in result))
        return result, False


@transaction.atomic
def manage_invitation(request, tenant_id, invitation_id, command, key=None):
    if command == "resend":
        candidate = (
            Invitation.objects.filter(pk=invitation_id, tenant_id=tenant_id)
            .values_list("destination_phone", flat=True)
            .first()
        )
        if candidate:
            lock_phone_ownership(candidate)
    with authorized(request, tenant_id) as (tenant, member, actor):
        invitation = (
            managed_invitations(tenant, member).select_for_update().filter(pk=invitation_id).first()
        )
        if invitation is None:
            fail("not_found", 404)
        if command == "revoke":
            if invitation.status == InvitationStatus.PENDING:
                status = (
                    InvitationStatus.REVOKED
                    if invitation.expires_at > timezone.now()
                    else InvitationStatus.EXPIRED
                )
                resolve_invitation(invitation, status, actor)
            elif invitation.status != InvitationStatus.REVOKED:
                fail("invitation_unavailable")
            return invitation
        issue_allowed(tenant, member, invitation.requested_role)
        row, replay = receipt(
            actor, "invite_resend", key, [tenant_id, invitation_id], tenant=tenant
        )
        if replay:
            return invitation
        if invitation.status != InvitationStatus.PENDING or invitation.expires_at <= timezone.now():
            fail("invitation_unavailable")
        if not inviter_allows(invitation.inviter, invitation.requested_role):
            fail("invitation_unavailable")
        previous = invitation.delivery_intents.select_for_update().latest("generation")
        if previous.status == DeliveryStatus.UNKNOWN:
            fail("delivery_outcome_unknown")
        if previous.status in LIVE:
            finish_receipt(row, invitation.pk)
            return invitation
        if previous.created_at + RESEND_COOLDOWN > timezone.now():
            fail("invitation_rate_limited", 429, retry_after=600)
        check_limits(tenant, actor, [invitation.destination_digest])
        InvitationDeliveryIntent.objects.create(
            invitation=invitation,
            requested_by=actor,
            generation=previous.generation + 1,
        )
        finish_receipt(row, invitation.pk)
        audit(tenant, actor, "invitation_resend_requested", target=invitation.pk)
        return invitation


def require_verified_phone(user):
    if not user.has_verified_phone:
        fail("verified_phone_required", 403)


@transaction.atomic
def personal_invitations(user):
    require_verified_phone(user)
    phone = user.phone_number
    digest = lock_phone_ownership(phone)[phone]
    user = User.objects.get(pk=user.pk)
    if not user.has_verified_phone or user.phone_number != phone or not public_user(user):
        fail("verified_phone_required", 403)
    revision = phone_revision(digest)
    eligible = list(
        Invitation.objects.filter(
            destination_digest=digest,
            status=InvitationStatus.PENDING,
            expires_at__gt=timezone.now(),
            tenant__mode=Mode.TEAM,
        )
        .exclude(tenant__status__in=[TenantStatus.SUSPENDED, TenantStatus.ARCHIVED])
        .select_related(
            "tenant",
            "inviter__user",
        )
    )
    ids = [
        row.pk
        for row in eligible
        if eligible_recipient(row, user, revision)
        and inviter_allows(row.inviter, row.requested_role)
    ]
    return (
        Invitation.objects.filter(
            pk__in=ids, status=InvitationStatus.PENDING, expires_at__gt=timezone.now()
        )
        .exclude(
            tenant__status__in=[
                TenantStatus.SUSPENDED,
                TenantStatus.ARCHIVED,
            ]
        )
        .select_related("tenant")
    )


@transaction.atomic
def consent(request, invitation_id, *, accept):
    require_verified_phone(request.user)
    phone = request.user.phone_number
    digest = lock_phone_ownership(phone)[phone]
    candidate = (
        Invitation.objects.filter(pk=invitation_id, destination_digest=digest)
        .values_list("tenant_id", "inviter__user_id")
        .first()
    )
    if not candidate:
        fail("not_found", 404)
    tenant_id, inviter_user_id = candidate
    actor = lock_public_session(request, other_users=(inviter_user_id,))
    if actor.phone_number != phone or not actor.has_verified_phone:
        fail("verified_phone_required", 403)
    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    tenant._correlation_id = request.correlation_id
    invitation = Invitation.objects.select_for_update().get(pk=invitation_id, tenant=tenant)
    invitation.tenant = tenant
    if not eligible_recipient(invitation, actor, phone_revision(digest)):
        fail("not_found", 404)
    expected = InvitationStatus.ACCEPTED if accept else InvitationStatus.DECLINED
    if invitation.status == expected and invitation.consumed_by_id == actor.pk:
        if accept:
            member = invitation.accepted_membership
            if member.status != MemberStatus.ACTIVE or member.role != invitation.requested_role:
                fail("invitation_unavailable")
            return member
        return None
    if invitation.status != InvitationStatus.PENDING or invitation.expires_at <= timezone.now():
        fail("invitation_unavailable")
    if tenant.status in (TenantStatus.SUSPENDED, TenantStatus.ARCHIVED) or not inviter_allows(
        invitation.inviter, invitation.requested_role
    ):
        fail("invitation_unavailable")
    if not accept:
        resolve_invitation(invitation, expected, actor)
        return None
    if not can_accept(tenant):
        fail("registration_incomplete")
    member, created = Membership.objects.select_for_update().get_or_create(
        user=actor,
        tenant=tenant,
        defaults={"role": invitation.requested_role},
    )
    profile, _ = StaffProfile.objects.get_or_create(membership=member)
    if (
        not created
        and member.status == MemberStatus.ACTIVE
        and member.role != invitation.requested_role
    ):
        fail("membership_role_conflict")
    if member.status == MemberStatus.INACTIVE:
        if profile.is_provider_enabled or (
            invitation.inviter.role == Role.MANAGER and member.role != Role.EMPLOYEE
        ):
            fail("membership_role_conflict")
        member.role = invitation.requested_role
        member.status, member.activated_at, member.deactivated_at = (
            MemberStatus.ACTIVE,
            timezone.now(),
            None,
        )
        member.save(
            update_fields=["role", "status", "activated_at", "deactivated_at", "updated_at"]
        )
        audit(tenant, actor, "membership_reactivated", target=member.pk, role=member.role)
    elif created:
        audit(tenant, actor, "membership_activated", target=member.pk, role=member.role)
    resolve_invitation(invitation, expected, actor, accepted=member)
    return member
