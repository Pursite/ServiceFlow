"""An explicit release gate for the future authoritative Booking integration."""

from django.apps import apps

from apps.tenants.services import fail


def occupied_ranges(provider_user_id, span, *, as_of):
    """Return UTC occupied ranges for a global provider without any booking metadata."""
    if apps.is_installed("apps.bookings"):
        fail("schedule_booking_check_unavailable", 503)
    return ()


def protect_capacity(tenant_id, profile_id, *, before, after, as_of):
    """Check unresolved obligations under the caller's shared Booking locks.

    Future Bookings must use before/after(first, last) to check removal of capacity
    intersecting immutable occupancy across all affected dates, without a horizon cap.
    """
    if apps.is_installed("apps.bookings"):
        fail("schedule_booking_check_unavailable", 503)
