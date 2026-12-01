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


def occupied_ranges(provider_user_id, span, *, as_of):
    if not apps.is_installed("apps.bookings"):
        return ()
    from apps.bookings.occupancy import occupied_ranges as booked

    return booked(provider_user_id, span, as_of=as_of)


def customer_starts(customer_id, starts, bundle, *, as_of):
    if not customer_id or not starts or not apps.is_installed("apps.bookings"):
        return starts
    from apps.bookings.occupancy import SEPARATION, available_customer_starts, busy

    rows = busy(customer_id, (starts[0], starts[-1] + bundle.duration + SEPARATION), as_of=as_of)
    return available_customer_starts(rows, starts, bundle.duration)


def protect_capacity(tenant_id, profile_id, *, before, after, as_of):
    if apps.is_installed("apps.bookings"):
        from apps.bookings.occupancy import protect_capacity as protect
        from apps.bookings.services import now_db

        try:
            as_of = now_db()
        except DatabaseError:
            fail("schedule_booking_check_unavailable", 503)
        protect(tenant_id, profile_id, before=before, after=after, as_of=as_of)
