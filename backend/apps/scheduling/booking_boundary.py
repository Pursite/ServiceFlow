"""Booking integrations for Scheduling, with an explicit optional-app boundary."""

from django.apps import apps
from django.db import DatabaseError
from django.utils import timezone

from apps.tenants.services import fail


def availability_time():
    if not apps.is_installed("apps.bookings"):
        return timezone.now()
    from apps.bookings.services import now_db

    try:
        return now_db()
    except DatabaseError:
        fail("schedule_booking_check_unavailable", 503)


def classify_starts(
    provider_id, tenant_id, profile_id, customer_id, starts, bundle, *, span, as_of
):
    if not apps.is_installed("apps.bookings"):
        return [{"starts_at": start, "state": "AVAILABLE"} for start in starts]
    from apps.bookings.occupancy import classify_starts as classify

    return classify(provider_id, tenant_id, profile_id, customer_id, starts, bundle, span, as_of)


def protect_capacity(tenant_id, profile_id, *, before, after, as_of):
    if apps.is_installed("apps.bookings"):
        from apps.bookings.occupancy import protect_capacity as protect
        from apps.bookings.services import now_db

        try:
            as_of = now_db()
        except DatabaseError:
            fail("schedule_booking_check_unavailable", 503)
        protect(tenant_id, profile_id, before=before, after=after, as_of=as_of)
