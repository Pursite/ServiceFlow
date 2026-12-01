from collections import Counter

from django.db import DatabaseError, connection, transaction

from apps.notifications.services import NotificationDedupeConflict

from . import services
from .models import Booking, BookingChangeRequest, ChangeState, State


def run_batch(identifiers, operation):
    results = Counter()
    for identifier in identifiers:
        try:
            outcome = operation(identifier)
        except NotificationDedupeConflict:
            outcome = "failed"
        except DatabaseError as error:
            if getattr(error.__cause__, "sqlstate", None) not in {"40P01", "40001", "55P03"}:
                raise
            outcome = "retryable_failure"
        results[outcome] += 1
    return results


def due_holds(now):
    return Booking.objects.filter(state=State.HELD, hold_expires_at__lte=now)


def due_requests(now):
    return BookingChangeRequest.objects.filter(state=ChangeState.PENDING, deadline__lte=now)


def _lock_booking(identifier):
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '2s'")
    return Booking.objects.select_for_update(skip_locked=True).filter(pk=identifier).first()


@transaction.atomic
def _expire_hold(identifier):
    booking = _lock_booking(identifier)
    if booking is None or booking.state != State.HELD:
        return "unchanged"
    services.expire_hold(booking, services.now_db())
    return "expired" if booking.state == State.EXPIRED else "unchanged"


@transaction.atomic
def _expire_request(booking_id):
    booking = _lock_booking(booking_id)
    if booking is None:
        return "unchanged"
    pending = booking.changes.select_for_update().filter(state=ChangeState.PENDING).first()
    if pending and services.expire_request(booking, pending, services.now_db()) is None:
        return "expired"
    return "unchanged"


def expire_due(*, limit):
    now = services.now_db()
    holds = list(
        due_holds(now).order_by("hold_expires_at", "pk").values_list("pk", flat=True)[:limit]
    )
    requests = list(
        due_requests(now).order_by("deadline", "pk").values_list("booking_id", flat=True)[:limit]
    )
    return run_batch(holds, _expire_hold), run_batch(requests, _expire_request)
