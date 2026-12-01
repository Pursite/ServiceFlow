from django.db import transaction

from . import services
from .models import Booking, BookingChangeRequest, ChangeState, State


def expire_due(*, limit):
    for identifier in list(
        Booking.objects.filter(
            state=State.HELD,
            hold_expires_at__lte=services.now_db(),
        )
        .order_by("hold_expires_at", "pk")
        .values_list("pk", flat=True)[:limit]
    ):
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update(skip_locked=True).filter(pk=identifier).first()
            )
            if booking:
                services.expire_hold(booking, services.now_db())
    for identifier in list(
        BookingChangeRequest.objects.filter(
            state=ChangeState.PENDING,
            deadline__lte=services.now_db(),
        )
        .order_by("deadline", "pk")
        .values_list("booking_id", flat=True)[:limit]
    ):
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update(skip_locked=True).filter(pk=identifier).first()
            )
            if booking:
                pending = (
                    booking.changes.select_for_update().filter(state=ChangeState.PENDING).first()
                )
                services.expire_request(booking, pending, services.now_db())
