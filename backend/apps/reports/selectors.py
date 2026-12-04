from datetime import timedelta

from django.db.models import Count, Exists, OuterRef, Q, Subquery, Sum
from django.db.models.functions import ExtractHour, ExtractWeekDay, TruncDate, TruncMonth

from apps.bookings.models import Booking, BookingEvent, BookingItem, State

from .filters import TEHRAN

CANCELLATIONS = (
    "customer_cancelled",
    "provider_cancelled",
    "recovery_cancelled",
    "mutually_cancelled",
)


def within(rows, field, period):
    first, last = period.bounds
    return rows.filter(**{f"{field}__gte": first, f"{field}__lt": last})


def confirmed(rows):
    return rows.filter(confirmed_at__isnull=False)


def appointment_rows(scope, period):
    return within(confirmed(scope), "starts_at", period)


def booking_summary(scope, period, now, locale, *, business=False, provider=False):
    bookings = confirmed(scope)
    appointments = appointment_rows(scope, period)
    live = appointments.exclude(state=State.CANCELLED)
    counts = appointments.aggregate(
        appointment_count=Count("pk"),
        upcoming=Count("pk", filter=Q(state=State.CONFIRMED, starts_at__gt=now)),
        in_progress=Count(
            "pk", filter=Q(state=State.CONFIRMED, starts_at__lte=now, ends_at__gt=now)
        ),
        past=Count("pk", filter=Q(state=State.CONFIRMED, ends_at__lte=now)),
        cancelled=Count("pk", filter=Q(state=State.CANCELLED)),
        booked_service_value=Sum("total_tomans", filter=~Q(state=State.CANCELLED), default=0),
        unique_customers=Count("customer_id", distinct=True),
    )
    counts["booked_service_value_tomans"] = str(counts.pop("booked_service_value"))
    events = event_counts(bookings, period)
    counts.update(events)
    if business:
        counts.update(acquisition(bookings, period))
        total, cancelled = counts["appointment_count"], counts["cancelled"]
        counts["cancellation_rate"] = {
            "numerator": cancelled,
            "denominator": total,
            "basis_points": (2 * cancelled * 10_000 + total) // (2 * total) if total else None,
        }
    else:
        counts["confirmed"] = within(bookings, "confirmed_at", period).count()
        counts.pop("unique_customers")
    breakdowns = {}
    if business or provider:
        breakdowns = operations_breakdowns(live, locale, business=business)
    return counts, {"bookings": trend(appointments, period)}, breakdowns


def event_counts(bookings, period):
    events = within(
        BookingEvent.objects.filter(booking_id__in=bookings.values("pk")), "recorded_at", period
    )
    return events.aggregate(
        accepted_reschedules=Count("pk", filter=Q(kind="rescheduled")),
        cancellation_activity=Count("pk", filter=Q(kind__in=CANCELLATIONS)),
    )


def acquisition(bookings, period):
    first, _ = period.bounds
    previous = bookings.filter(customer_id=OuterRef("customer_id"), confirmed_at__lt=first)
    participants = within(bookings, "confirmed_at", period).annotate(returning=Exists(previous))
    return participants.aggregate(
        confirmed=Count("pk"),
        new_customers=Count("customer_id", distinct=True, filter=Q(returning=False)),
        returning_customers=Count("customer_id", distinct=True, filter=Q(returning=True)),
    )


def trend(rows, period):
    bucket = (
        TruncDate("starts_at", tzinfo=TEHRAN)
        if period.grain == "day"
        else TruncMonth("starts_at", tzinfo=TEHRAN)
    )
    points = (
        rows.annotate(bucket=bucket).values("bucket").annotate(count=Count("pk")).order_by("bucket")
    )
    amounts = {
        (point["bucket"] if period.grain == "day" else point["bucket"].date()): point["count"]
        for point in points
    }
    cursor = period.start if period.grain == "day" else period.start.replace(day=1)
    result = []
    while cursor < period.end:
        result.append({"date": cursor, "count": amounts.get(cursor, 0)})
        cursor = (
            cursor + timedelta(days=1)
            if period.grain == "day"
            else (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        )
    return result


def operations_breakdowns(bookings, locale, *, business):
    items = BookingItem.objects.filter(booking_id__in=bookings.values("pk")).order_by()
    latest = items.filter(service_id=OuterRef("service_id")).order_by("-booking__starts_at", "-pk")
    name = "name_fa" if locale == "fa" else "name"
    service_counts = (
        items.values("service_id")
        .annotate(
            count=Count("booking_id", distinct=True),
            label=Subquery(latest.values(name)[:1]),
        )
        .order_by("-count", "service_id")[:10]
    )
    result = {
        "services": [
            {"id": row["service_id"], "label": row["label"], "count": row["count"]}
            for row in service_counts
        ]
    }
    if business:
        latest_booking = bookings.filter(staff_profile_id=OuterRef("staff_profile_id")).order_by(
            "-starts_at", "-pk"
        )
        staff = (
            bookings.order_by()
            .values("staff_profile_id")
            .annotate(
                count=Count("pk"),
                label=Subquery(latest_booking.values("provider_label")[:1]),
            )
            .order_by("-count", "staff_profile_id")[:10]
        )
        result["staff"] = [
            {"id": row["staff_profile_id"], "label": row["label"], "count": row["count"]}
            for row in staff
        ]
    distribution = (
        bookings.order_by()
        .annotate(
            weekday=ExtractWeekDay("starts_at", tzinfo=TEHRAN),
            hour=ExtractHour("starts_at", tzinfo=TEHRAN),
        )
        .values("weekday", "hour")
        .annotate(count=Count("pk"))
    )
    weekdays, hours = {}, {}
    for row in distribution:
        weekday, hour = row["weekday"], row["hour"]
        weekdays[weekday] = weekdays.get(weekday, 0) + row["count"]
        hours[hour] = hours.get(hour, 0) + row["count"]
    result["weekdays"] = [{"weekday": k, "count": v} for k, v in sorted(weekdays.items())]
    result["hours"] = [{"hour": k, "count": v} for k, v in sorted(hours.items())]
    return result


def booking_history(rows):
    return rows.values(
        "id",
        "tenant_id",
        "staff_profile_id",
        "tenant_label",
        "provider_label",
        "state",
        "starts_at",
        "ends_at",
        "confirmed_at",
        "total_tomans",
    ).order_by("-starts_at", "-id")


def history_booking_scope(actor_id):
    return Booking.objects.filter(customer_id=actor_id)
