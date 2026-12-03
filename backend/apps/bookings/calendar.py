from apps.accounts.services.authentication import public_user
from apps.catalog import tenant_selectors
from apps.catalog.models import MEDICAL_CATEGORY, Service, StaffService
from apps.scheduling import engine, selectors
from apps.tenants import medical
from apps.tenants.models import MemberStatus
from apps.tenants.publication import publishable_tenants
from apps.tenants.services import fail


def provider_safety(tenant, profile, provider):
    member = profile.membership
    return (
        member.status == MemberStatus.ACTIVE
        and profile.is_provider_enabled
        and public_user(provider)
        and publishable_tenants().filter(pk=tenant.pk).exists()
        and (
            not tenant.category_id
            or tenant.category.slug != MEDICAL_CATEGORY
            or medical.matching_provider_specialties(tenant, profile).exists()
        )
    )


def locked_offerings(tenant_id, profile_id, ids):
    candidate = StaffService.objects.filter(
        tenant_id=tenant_id, staff_profile_id=profile_id, pk__in=ids
    )
    list(
        Service.objects.select_for_update()
        .filter(pk__in=candidate.values("service_id"))
        .order_by("pk")
    )
    return {
        row.pk: row
        for row in candidate.select_for_update(of=("self",))
        .select_related("service")
        .order_by("pk")
    }


def select_offerings(tenant, profile, submitted):
    ids = [row["id"] for row in submitted]
    rows = locked_offerings(tenant.pk, profile.pk, ids)
    visible = tenant_selectors.public_offerings(tenant.pk, profile.pk).filter(pk__in=ids)
    if len(rows) != len(ids) or visible.count() != len(ids):
        fail("not_found", 404)
    if any(str(rows[row["id"]].revision) != row["configuration_revision"] for row in submitted):
        fail("offering_terms_changed")
    return [rows[identifier] for identifier in ids]


def compatible(booking, *, active_only=False):
    ids = [item.offering_id for item in booking.items.all()]
    rows = medical.market_offerings(StaffService.objects.filter(pk__in=ids))
    if active_only:
        rows = rows.filter(is_active=True)
    return rows.count() == len(ids)


def assert_compatible(booking):
    if not compatible(booking):
        fail("booking_time_unavailable")


def assert_start_time(policy, bundle, start, *, now):
    if start < now or start > now + 91 * engine.DAY:
        fail("booking_time_unavailable")
    lower, upper = engine.booking_window(policy, now)
    occupied_start, occupied_end = bundle.occupied_at(start)
    if occupied_start < now or not lower <= start < upper or not policy.revision:
        fail("booking_time_unavailable")
    local = start.astimezone(engine.TEHRAN)
    if (
        local.second
        or local.microsecond
        or (local.hour * 60 + local.minute) % policy.slot_increment_minutes
    ):
        fail("booking_time_unavailable")
    return occupied_start, occupied_end


def assert_start(profile, policy, bundle, start, *, now):
    occupied_start, occupied_end = assert_start_time(policy, bundle, start, now=now)
    free = selectors.read_calendar(
        profile.pk,
        engine.local_date(occupied_start),
        engine.local_date(occupied_end),
    )
    if not any(left <= occupied_start and occupied_end <= right for left, right in free):
        fail("booking_time_unavailable")


def frozen_bundle(booking):
    return engine.Bundle(
        engine.MINUTE * booking.preparation_minutes,
        engine.MINUTE * booking.duration_minutes,
        engine.MINUTE * booking.trailing_minutes,
    )
