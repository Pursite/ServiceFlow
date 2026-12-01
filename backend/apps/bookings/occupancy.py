from datetime import timedelta

from django.db import DatabaseError
from django.db.models import Q
from psycopg.types.range import Range

from apps.scheduling import engine
from apps.tenants.services import fail

from .models import BookingOccupancy, Party, State

SEPARATION = timedelta(minutes=30)


def live(as_of, prefix=""):
    return Q(**{f"{prefix}state": State.CONFIRMED}) | Q(
        **{f"{prefix}state": State.HELD, f"{prefix}hold_expires_at__gt": as_of}
    )


def as_tuple(span):
    return span.lower, span.upper


def provider_span(booking):
    return (
        booking.starts_at - engine.MINUTE * booking.preparation_minutes,
        booking.ends_at + engine.MINUTE * booking.trailing_minutes,
    )


def sync(booking, *, create=False):
    for party, user_id, physical, separation in (
        (Party.PROVIDER, booking.provider_id, Range(*provider_span(booking)), None),
        (
            Party.CUSTOMER,
            booking.customer_id,
            Range(booking.starts_at, booking.ends_at),
            Range(booking.starts_at, booking.ends_at + SEPARATION),
        ),
    ):
        values = dict(
            user_id=user_id,
            physical=physical,
            separation=separation,
            blocking=booking.state in (State.HELD, State.CONFIRMED),
        )
        if create:
            BookingOccupancy.objects.create(booking=booking, role=party, **values)
        elif BookingOccupancy.objects.filter(booking=booking, role=party).update(**values) != 1:
            fail("provider_booking_check_unavailable", 503)


def busy(user_id, span, *, as_of, exclude=None):
    rows = BookingOccupancy.objects.filter(
        live(as_of, "booking__"),
        user_id=user_id,
        blocking=True,
    ).filter(
        Q(physical__overlap=Range(*span)) | Q(role=Party.CUSTOMER, separation__overlap=Range(*span))
    )
    if exclude is not None:
        rows = rows.exclude(booking_id=exclude)
    try:
        return list(rows.values_list("role", "physical", "separation"))
    except DatabaseError:
        fail("schedule_booking_check_unavailable", 503)


def occupied_ranges(provider_user_id, span, *, as_of):
    try:
        return list(
            as_tuple(value)
            for value in BookingOccupancy.objects.filter(
                live(as_of, "booking__"),
                user_id=provider_user_id,
                blocking=True,
                physical__overlap=Range(*span),
            ).values_list("physical", flat=True)
        )
    except DatabaseError:
        fail("schedule_booking_check_unavailable", 503)


def overlaps(left, right):
    return left[0] < right[1] and right[0] < left[1]


def customer_has_conflict(rows, start, end):
    return any(
        overlaps((start, end + SEPARATION), as_tuple(separation))
        if role == Party.CUSTOMER
        else overlaps((start, end), as_tuple(physical))
        for role, physical, separation in rows
    )


def available_customer_starts(rows, starts, duration):
    physical = engine.merge(as_tuple(span) for role, span, _ in rows if role == Party.PROVIDER)
    separated = engine.merge(as_tuple(span) for role, _, span in rows if role == Party.CUSTOMER)
    work_index = separation_index = 0
    free = []
    for start in starts:
        while work_index < len(physical) and physical[work_index][1] <= start:
            work_index += 1
        while separation_index < len(separated) and separated[separation_index][1] <= start:
            separation_index += 1
        end = start + duration
        if work_index < len(physical) and physical[work_index][0] < end:
            continue
        if separation_index < len(separated) and separated[separation_index][0] < end + SEPARATION:
            continue
        free.append(start)
    return free


def assert_free(provider_id, customer_id, bundle, start, *, now, exclude=None):
    span = bundle.occupied_at(start)
    if any(
        overlaps(span, as_tuple(physical))
        for _, physical, _ in busy(provider_id, span, as_of=now, exclude=exclude)
    ):
        fail("booking_time_unavailable")
    end = start + bundle.duration
    if customer_has_conflict(
        busy(customer_id, (start, end + SEPARATION), as_of=now, exclude=exclude),
        start,
        end,
    ):
        fail("booking_time_unavailable")


def provider_obligations(tenant_id, profile_id, *, as_of):
    rows = BookingOccupancy.objects.filter(
        live(as_of, "booking__"),
        booking__tenant_id=tenant_id,
        role=Party.PROVIDER,
        blocking=True,
        physical__endswith__gt=as_of,
    )
    if profile_id is not None:
        rows = rows.filter(booking__staff_profile_id=profile_id)
    return rows


def protect_capacity(tenant_id, profile_id, *, before, after, as_of):
    try:
        ranges = list(
            provider_obligations(tenant_id, profile_id, as_of=as_of).values_list(
                "physical", flat=True
            )
        )
    except DatabaseError:
        fail("schedule_booking_check_unavailable", 503)
    spans = [(max(value.lower, as_of), value.upper) for value in ranges]
    affected_dates = engine.merge(
        (engine.local_date(start), engine.local_date(end) + engine.DAY) for start, end in spans
    )
    for first, stop in affected_dates:
        removed = engine.subtract(before(first, stop - engine.DAY), after(first, stop - engine.DAY))
        if any(overlaps(span, lost) for span in spans for lost in removed):
            fail("schedule_has_active_bookings")


def ensure_provider_can_stop(tenant_id, profile_id, *, as_of):
    try:
        active = provider_obligations(tenant_id, profile_id, as_of=as_of).exists()
    except DatabaseError:
        fail("provider_booking_check_unavailable", 503)
    if active:
        fail("provider_has_active_bookings")
