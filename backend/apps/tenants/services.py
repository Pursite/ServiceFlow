import hashlib
import hmac
import json
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from django.apps import apps
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import OwnerIdentity, User
from apps.accounts.services.authentication import lock_public_session
from apps.catalog.models import BusinessCategory, Profession
from apps.locations.selectors import IRAN, IRAN_TIMEZONE
from apps.locations.services import InvalidSelection, lock_city_hierarchy

from .models import (
    BusinessLocation,
    InvitationStatus,
    Membership,
    MemberStatus,
    Mode,
    Role,
    StaffProfession,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
    TenantCommandReceipt,
    TenantLegalDetails,
    TenantStatus,
    TimezoneSource,
)


class TenantError(Exception):
    def __init__(self, code, status=409, *, fields=None, retry_after=None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.fields = fields
        self.retry_after = retry_after


OWNER = (Role.OWNER,)
OPERATORS = (Role.OWNER, Role.MANAGER)
ALL_ROLES = tuple(Role.values)
AUDIT_FIELDS = {
    "geographic_publication_withdrawn": ("release",),
    "service_currency_changed": ("previous", "current"),
    "service_offering_created": ("service_id", "provider_id", "kind"),
    "service_offering_updated": ("service_id", "provider_id", "fields", "changes"),
    "service_offering_activation": ("service_id", "provider_id", "changes"),
    "service_offering_owner_override": ("service_id", "provider_id", "fields", "changes"),
    "profile_changed": ("fields",),
    "staff_profile_changed": ("fields",),
    "mode_changed": ("previous", "mode"),
    "provider_eligibility_changed": ("enabled",),
    "membership_role_changed": ("previous", "role"),
    "membership_activated": ("role",),
    "membership_reactivated": ("role",),
    **{
        f"invitation_{event}": ("role",)
        for event in ("created", "accepted", "declined", "expired", "revoked")
    },
    **{
        f"moderation_{event}": ("status", "reason")
        for event in ("approve", "reject", "suspend", "restore")
    },
}


def fail(code, status=409, **extra):
    raise TenantError(code, status, **extra)


def audit(tenant, actor, event, *, target=None, **metadata):
    safe_metadata = {key: metadata[key] for key in AUDIT_FIELDS.get(event, ()) if key in metadata}
    TenantAuditEvent.objects.create(
        tenant=tenant,
        actor=actor,
        event_type=event,
        target_id=target,
        correlation_id=getattr(tenant, "_correlation_id", None) or uuid4(),
        metadata=safe_metadata,
    )


def active_memberships(user):
    return Membership.objects.filter(user=user, status=MemberStatus.ACTIVE)


def workspace(request, tenant_id, roles=ALL_ROLES, *, restricted=False):
    member = (
        active_memberships(request.user)
        .select_related("tenant")
        .filter(tenant_id=tenant_id)
        .first()
    )
    if member is None:
        fail("not_found", 404)
    if member.role not in roles:
        fail("forbidden", 403)
    if (
        restricted
        and member.tenant.status in (TenantStatus.SUSPENDED, TenantStatus.ARCHIVED)
        and member.role != Role.OWNER
    ):
        fail("forbidden", 403)
    return member.tenant, member


@contextmanager
def authorized(request, tenant_id, roles=OPERATORS, *, member_id=None, allow_suspended=False):
    # These candidate IDs are used only to acquire account locks in stable order.
    other_users = ()
    if member_id:
        other_users = tuple(
            Membership.objects.filter(pk=member_id, tenant_id=tenant_id).values_list(
                "user_id", flat=True
            )
        )
    with transaction.atomic():
        actor = lock_public_session(request, other_users=other_users)
        tenant = Tenant.objects.select_for_update().filter(pk=tenant_id).first()
        if tenant is None:
            fail("not_found", 404)
        tenant._correlation_id = request.correlation_id
        membership = (
            Membership.objects.select_for_update()
            .filter(
                tenant=tenant,
                user=actor,
                status=MemberStatus.ACTIVE,
            )
            .first()
        )
        if membership is None:
            fail("not_found", 404)
        if membership.role not in roles:
            fail("forbidden", 403)
        if tenant.status == TenantStatus.ARCHIVED or (
            tenant.status == TenantStatus.SUSPENDED
            and not (allow_suspended and membership.role == Role.OWNER)
        ):
            fail("invalid_transition")
        yield tenant, membership, actor


def receipt(actor, scope, key, data, *, tenant=None):
    fingerprint = hmac.new(
        settings.SECRET_KEY.encode(),
        json.dumps(data, sort_keys=True, default=str).encode(),
        hashlib.sha256,
    ).hexdigest()
    row = (
        TenantCommandReceipt.objects.select_for_update()
        .filter(actor=actor, scope=scope, key=key)
        .first()
    )
    now = timezone.now()
    if row and row.expires_at <= now:
        row.delete()
        row = None
    if row:
        if not hmac.compare_digest(row.fingerprint, fingerprint):
            fail("idempotency_conflict")
        if row.state != "COMPLETED":
            fail("operation_in_progress", retry_after=5)
        return row, True
    return TenantCommandReceipt.objects.create(
        actor=actor,
        tenant=tenant,
        scope=scope,
        key=key,
        fingerprint=fingerprint,
        expires_at=now + timedelta(days=30),
    ), False


def finish_receipt(row, *ids):
    row.result_ids = [str(value) for value in ids]
    row.state = "COMPLETED"
    row.save(update_fields=["result_ids", "state", "tenant"])


@transaction.atomic
def create_draft(request, key):
    actor = lock_public_session(request)
    row, replay = receipt(actor, "draft", key, {})
    if replay:
        return workspace(request, row.result_ids[0])[0], True
    recent = Membership.objects.filter(
        user=actor, role=Role.OWNER, created_at__gte=timezone.now() - timedelta(days=1)
    )
    if recent.count() >= 30:
        fail("draft_rate_limited", 429, retry_after=3600)
    tenant = Tenant.objects.create()
    tenant._correlation_id = request.correlation_id
    member = Membership.objects.create(tenant=tenant, user=actor, role=Role.OWNER)
    StaffProfile.objects.create(membership=member)
    audit(tenant, actor, "draft_created", target=tenant.pk)
    row.tenant = tenant
    finish_receipt(row, tenant.pk)
    return tenant, False


def check_revision(tenant, revision):
    if revision is None:
        fail("revision_required", 428)
    if revision != tenant.revision:
        fail("stale_revision", 412)


def transition(tenant, status):
    tenant.status = status
    tenant.status_changed_at = timezone.now()


def save_workspace(tenant, actor, event, *, public=False, target=None, **metadata):
    if public and tenant.status in (TenantStatus.APPROVED, TenantStatus.PENDING_REVIEW):
        transition(tenant, TenantStatus.DRAFT)
        tenant.moderation_code = ""
        tenant.moderation_note = ""
        audit(tenant, actor, "publication_withdrawn", target=tenant.pk)
    tenant.revision += 1
    tenant.save()
    audit(tenant, actor, event, target=target, **metadata)


def change_profile(tenant, member, actor, data):
    if member.role != Role.OWNER and {"name", "category_slug"} & data.keys():
        fail("forbidden", 403)
    if "category_slug" in data:
        slug = data.pop("category_slug")
        category = BusinessCategory.objects.select_for_update(no_key=True).filter(slug=slug).first()
        if not category or (not category.is_active and tenant.category_id != category.pk):
            fail("category_unavailable", 400)
        data["category_id"] = category.pk
    changed = [key for key, value in data.items() if getattr(tenant, key) != value]
    if changed:
        for key in changed:
            setattr(tenant, key, data[key])
        if tenant.registration_completed_at and any(
            key in {"name", "category_slug", "description", "contact_phone", "mode"}
            for key in missing_fields(tenant)
        ):
            fail("registration_incomplete")
        save_workspace(tenant, actor, "profile_changed", public=True, fields=sorted(changed))


def change_mode(tenant, actor, mode):
    if mode == tenant.mode:
        return
    if mode == Mode.SOLO and (
        tenant.registration_completed_at
        or tenant.memberships.exclude(role=Role.OWNER).exists()
        or tenant.invitations.filter(
            status=InvitationStatus.PENDING, expires_at__gt=timezone.now()
        ).exists()
    ):
        fail("invalid_transition")
    before = tenant.mode
    tenant.mode = mode
    save_workspace(tenant, actor, "mode_changed", previous=before, mode=mode)


def location_for(tenant):
    return (
        BusinessLocation.objects.select_related(
            "city__region__country", "region__country", "fallback_country"
        )
        .filter(tenant=tenant)
        .first()
    )


def location_matches(location):
    return (
        location.address_confirmed_at is not None
        and location.region_id is not None
        and location.fallback_country_id is None
        and location.city.region_id == location.region_id
        and location.city.is_available
    )


def locked_geography(region_id, city_id):
    try:
        return lock_city_hierarchy(city_id=city_id, country_id=IRAN, region_id=region_id)
    except InvalidSelection:
        fail("invalid_location", 400)


def lock_geographic_publication_tenants():
    # Workspace writers and moderation lock the tenant before locking geography.
    return list(Tenant.objects.select_for_update().order_by("pk").values_list("pk", flat=True))


def withdraw_invalid_geographic_publications(locked_ids, release):
    tenants = Tenant.objects.filter(
        pk__in=locked_ids, status__in=(TenantStatus.APPROVED, TenantStatus.PENDING_REVIEW)
    ).order_by("pk")
    for tenant in tenants.iterator():
        location = location_for(tenant)
        if location and location_matches(location):
            continue
        if location and location.address_confirmed_at is not None:
            location.address_confirmed_at = None
            location.save(update_fields=("address_confirmed_at", "updated_at"))
        save_workspace(
            tenant, None, "geographic_publication_withdrawn", public=True, release=release
        )


def change_location(tenant, actor, data):
    if (
        data.get("country_code", IRAN) != IRAN
        or data.get("administrative_area_text")
        or data.get("region_id") is None
    ):
        fail("invalid_location", 400)
    old = location_for(tenant)
    _, region, city = locked_geography(data["region_id"], data["city_id"])
    values = {
        "city_id": city.pk,
        "region_id": region.pk,
        "fallback_country_id": None,
        "administrative_area_text": "",
        "address": data["address"],
        **{
            key: data[key]
            for key in (
                "postal_code",
                "address_detail",
                "has_building_number",
                "building_number",
                "floor",
                "unit",
            )
        },
    }
    if (
        old
        and old.address_confirmed_at
        and all(getattr(old, key) == value for key, value in values.items())
    ):
        return old
    if not old or old.city_id != city.pk:
        values.update(operational_timezone=IRAN_TIMEZONE, timezone_source=TimezoneSource.CITY)
    values["address_confirmed_at"] = timezone.now()
    BusinessLocation.objects.update_or_create(tenant=tenant, defaults=values)
    save_workspace(tenant, actor, "location_changed", public=True)
    return location_for(tenant)


def change_legal_details(tenant, actor, data):
    current = TenantLegalDetails.objects.filter(tenant=tenant).first()
    if current and all(getattr(current, key) == value for key, value in data.items()):
        return current
    row, _ = TenantLegalDetails.objects.update_or_create(tenant=tenant, defaults=data)
    save_workspace(tenant, actor, "legal_details_changed", public=True)
    return row


def identity_status(tenant):
    owner = Membership.objects.filter(
        tenant=tenant,
        role=Role.OWNER,
        status=MemberStatus.ACTIVE,
        user__is_active=True,
        user__retired_at__isnull=True,
    ).values("user_id")
    return (
        OwnerIdentity.objects.filter(user_id__in=owner).values_list("status", flat=True).first()
        or "NOT_SUBMITTED"
    )


def change_timezone(tenant, actor, value):
    location = location_for(tenant)
    if location is None:
        fail("invalid_location", 409)
    source = TimezoneSource.CITY if value is None else TimezoneSource.MANUAL
    value = location.city.timezone if value is None else value
    if (location.operational_timezone, location.timezone_source) != (value, source):
        location.operational_timezone, location.timezone_source = value, source
        location.save(update_fields=["operational_timezone", "timezone_source", "updated_at"])
        save_workspace(tenant, actor, "timezone_changed")
    return location


def missing_fields(tenant):
    required = ("name", "category_id", "description", "contact_phone", "mode")
    missing = [
        "category_slug" if key == "category_id" else key
        for key in required
        if not getattr(tenant, key)
    ]
    location = location_for(tenant)
    if not location or not location_matches(location):
        missing.extend(("region_id", "city_id", "address", "postal_code", "building_number"))
    if not TenantLegalDetails.objects.filter(tenant=tenant).exists():
        missing.append("legal_details")
    if identity_status(tenant) in (
        "NOT_SUBMITTED",
        OwnerIdentity.Status.REQUIRES_RESUBMISSION,
        OwnerIdentity.Status.REJECTED,
    ):
        missing.append("owner_identity")
    return missing


def verify_registration(tenant, *, initial=False):
    if missing_fields(tenant):
        fail("registration_incomplete")
    location = location_for(tenant)
    if (
        initial
        and not BusinessCategory.objects.select_for_update(no_key=True)
        .filter(pk=tenant.category_id, is_active=True)
        .exists()
    ):
        fail("category_unavailable", 400)
    locked_geography(location.region_id, location.city_id)


def registration(tenant, actor, command):
    if command == "complete":
        if tenant.registration_completed_at:
            return
        if tenant.status != TenantStatus.DRAFT:
            fail("invalid_transition")
        verify_registration(tenant, initial=True)
        tenant.registration_completed_at = timezone.now()
        save_workspace(tenant, actor, "registration_completed")
        return
    if tenant.status == TenantStatus.PENDING_REVIEW:
        return
    if (
        tenant.status not in (TenantStatus.DRAFT, TenantStatus.REJECTED)
        or not tenant.registration_completed_at
    ):
        fail("invalid_transition")
    verify_registration(tenant)
    transition(tenant, TenantStatus.PENDING_REVIEW)
    tenant.moderation_note = tenant.moderation_code = ""
    save_workspace(tenant, actor, "moderation_submitted")


@transaction.atomic
def moderate(actor, tenant_id, decision, revision, *, reason="", note=""):
    actor_id = actor.pk
    owner_ids = list(
        Membership.objects.filter(
            tenant_id=tenant_id, role=Role.OWNER, status=MemberStatus.ACTIVE
        ).values_list("user_id", flat=True)
    )
    actors = {
        user.pk: user
        for user in User.objects.select_for_update()
        .filter(pk__in={actor_id, *owner_ids})
        .order_by("pk")
    }
    actor = actors.get(actor_id)
    if (
        actor is None
        or not actor.is_active
        or not actor.is_staff
        or not actor.has_perm("tenants.moderate_tenant")
    ):
        fail("forbidden", 403)
    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    check_revision(tenant, revision)
    options = {
        "approve": ([TenantStatus.PENDING_REVIEW], TenantStatus.APPROVED),
        "reject": ([TenantStatus.PENDING_REVIEW], TenantStatus.REJECTED),
        "suspend": ([TenantStatus.APPROVED, TenantStatus.PENDING_REVIEW], TenantStatus.SUSPENDED),
        "restore": ([TenantStatus.SUSPENDED], TenantStatus.DRAFT),
    }
    if decision not in options or tenant.status not in options[decision][0]:
        fail("invalid_transition")
    if decision == "approve":
        if (
            not Membership.objects.filter(
                tenant=tenant, role=Role.OWNER, status=MemberStatus.ACTIVE, user_id__in=owner_ids
            ).exists()
            or identity_status(tenant) != OwnerIdentity.Status.APPROVED
        ):
            fail("owner_identity_review_required")
        verify_registration(tenant)
    transition(tenant, options[decision][1])
    tenant.moderation_code, tenant.moderation_note = reason, note
    save_workspace(
        tenant, actor, "moderation_" + decision, status=str(tenant.status), reason=reason
    )
    return tenant


def scoped_members(tenant, member):
    rows = Membership.objects.filter(tenant=tenant)
    if member.role == Role.MANAGER:
        return rows.filter(role=Role.EMPLOYEE) | rows.filter(pk=member.pk)
    if member.role == Role.EMPLOYEE:
        return rows.filter(pk=member.pk)
    return rows


def staff_target(tenant, member, member_id, *, lock=False):
    rows = scoped_members(tenant, member)
    if lock:
        rows = rows.select_for_update()
    target = rows.filter(pk=member_id).first()
    if target is None:
        fail("not_found", 404)
    profiles = StaffProfile.objects.select_for_update() if lock else StaffProfile.objects
    return target, profiles.get(membership=target)


def ensure_provider_can_stop():
    # The Bookings release must replace this gate with the locked obligation check.
    if apps.is_installed("apps.bookings"):
        fail("provider_booking_check_unavailable", 503)


def set_provider_eligibility(tenant, member, target, profile, value):
    if member.role != Role.OWNER:
        fail("forbidden", 403)
    if profile.is_provider_enabled == value:
        return
    if value:
        if not tenant.registration_completed_at or target.status != MemberStatus.ACTIVE:
            fail("invalid_transition")
    else:
        ensure_provider_can_stop()
    profile.is_provider_enabled = value
    profile.save(update_fields=["is_provider_enabled", "updated_at"])
    audit(tenant, member.user, "provider_eligibility_changed", target=target.pk, enabled=value)


def revoke_issued(tenant, membership, actor):
    from .invitations import resolve_invitation

    for pending in (
        tenant.invitations.select_for_update()
        .filter(inviter=membership, status=InvitationStatus.PENDING)
        .order_by("pk")
    ):
        resolve_invitation(pending, InvitationStatus.REVOKED, actor)


def remove_membership(tenant, member, target, profile):
    if target.role == Role.OWNER:
        fail("final_owner_protected")
    if target.status == MemberStatus.INACTIVE:
        return
    if member.role != Role.OWNER and profile.is_provider_enabled:
        fail("provider_disable_required")
    if profile.is_provider_enabled:
        set_provider_eligibility(tenant, member, target, profile, False)
    else:
        ensure_provider_can_stop()
    target.status, target.deactivated_at = MemberStatus.INACTIVE, timezone.now()
    target.save(update_fields=["status", "deactivated_at", "updated_at"])
    revoke_issued(tenant, target, member.user)
    audit(tenant, member.user, "membership_deactivated", target=target.pk)


def change_role(tenant, member, target, role):
    if member.role != Role.OWNER:
        fail("forbidden", 403)
    if target.role == Role.OWNER:
        fail("final_owner_protected")
    if target.status != MemberStatus.ACTIVE:
        fail("invalid_transition")
    if target.role != role:
        previous = target.role
        target.role = role
        target.save(update_fields=["role", "updated_at"])
        if role == Role.EMPLOYEE:
            revoke_issued(tenant, target, member.user)
        audit(
            tenant,
            member.user,
            "membership_role_changed",
            target=target.pk,
            previous=previous,
            role=role,
        )


def change_professions(tenant, actor, profile, slugs):
    current = {
        row.profession.slug: row
        for row in StaffProfession.objects.filter(staff_profile=profile).select_related(
            "profession"
        )
    }
    requested = set(slugs)
    added = list(
        Profession.objects.select_for_update(no_key=True)
        .filter(
            slug__in=requested - current.keys(),
            is_active=True,
        )
        .order_by("pk")
    )
    if len(added) != len(requested - current.keys()):
        fail("profession_unavailable", 400)
    drop = [row.pk for slug, row in current.items() if slug not in requested]
    if added or drop:
        StaffProfession.objects.filter(pk__in=drop).delete()
        StaffProfession.objects.bulk_create(
            [StaffProfession(staff_profile=profile, profession=item) for item in added]
        )
        audit(tenant, actor, "staff_professions_changed", target=profile.pk)


def archive(tenant, actor):
    from .invitations import resolve_invitation

    ensure_provider_can_stop()
    for pending in (
        tenant.invitations.select_for_update()
        .filter(status=InvitationStatus.PENDING)
        .order_by("pk")
    ):
        resolve_invitation(pending, InvitationStatus.REVOKED, actor)
    transition(tenant, TenantStatus.ARCHIVED)
    save_workspace(tenant, actor, "tenant_archived")
