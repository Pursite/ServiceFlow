import json
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.tenants.services import fail

from .models import BookingEvent, BookingNoticeIntent, FinancialAction


def fingerprint(command, key=None):
    text = json.dumps(command, sort_keys=True, default=str, separators=(",", ":"))
    return salted_hmac(
        "serviceflow.bookings.command.v1", text, secret=key, algorithm="sha256"
    ).hexdigest()


def replay(actor_id, key, command):
    row = (
        BookingEvent.objects.filter(actor_id=actor_id, request_key=key)
        .select_related("booking", "change")
        .first()
    )
    if row and not any(
        constant_time_compare(row.request_fingerprint, fingerprint(command, secret))
        for secret in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS)
    ):
        fail("idempotency_conflict")
    return row


def emit(
    booking,
    kind,
    now,
    *,
    actor_id=None,
    previous=None,
    change=None,
    key=None,
    command=None,
    correlation=None,
    financial=FinancialAction.NONE,
    receipt=None,
    recipients=(),
    actor_locale="fa",
):
    event = BookingEvent.objects.create(
        booking=booking,
        actor_id=actor_id,
        kind=kind,
        recorded_at=now,
        actor_locale=actor_locale,
        revision=booking.revision,
        change=change,
        previous_state=previous[0] if previous else "",
        previous_start=previous[1] if previous else None,
        next_state=booking.state,
        next_start=booking.starts_at,
        financial_action=financial,
        request_key=key,
        request_fingerprint=fingerprint(command) if key else "",
        correlation_id=correlation or uuid4(),
        receipt_reference=receipt.reference if receipt else None,
        receipt_amount_tomans=receipt.amount_tomans if receipt else None,
    )
    locales = {booking.customer_id: booking.customer_locale, booking.provider_id: "fa"}
    for user_id in set(recipients):
        known = booking.events.filter(actor_id=user_id).order_by("-recorded_at", "-id")
        locales[user_id] = known.values_list("actor_locale", flat=True).first() or locales[user_id]
    deadline = change.deadline if kind == "change_requested" else now + timedelta(hours=24)
    BookingNoticeIntent.objects.bulk_create(
        [
            BookingNoticeIntent(
                event=event,
                recipient_id=user_id,
                deadline=deadline,
                next_attempt_at=now,
                locale=locales[user_id],
            )
            for user_id in set(recipients)
        ]
    )
    return event
