from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.db.models import Exists, OuterRef, Q

from apps.accounts.services.authentication import public_user
from apps.common.contacts import is_iran_mobile
from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.contracts import BOOKING_TEMPLATE, BookingMessageContext, GuardDecision
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.models import Channel, NotificationDelivery
from apps.notifications.models import State as DeliveryState
from apps.notifications.services import check_delivery_configuration, enqueue_notification
from apps.notifications.worker import retire_unsubmitted_booking_sms

from .maintenance import run_batch
from .models import Booking, BookingEvent, BookingNoticeIntent, ChangeState, NoticeState, State
from .services import now_db

PAUSE = timedelta(minutes=2)


def _lock(identifier, *, skip_locked=False):
    candidate = (
        BookingNoticeIntent.objects.filter(pk=identifier)
        .values_list("recipient_id", "event__booking_id")
        .first()
    )
    if not candidate:
        return None, None
    recipient = (
        get_user_model()
        .objects.select_for_update(skip_locked=skip_locked)
        .filter(pk=candidate[0])
        .first()
    )
    if recipient is None or not (
        Booking.objects.select_for_update(skip_locked=skip_locked).filter(pk=candidate[1]).first()
    ):
        return None, None
    intent = (
        BookingNoticeIntent.objects.select_for_update(of=("self",), skip_locked=skip_locked)
        .select_related(
            "event__booking",
            "event__change",
        )
        .filter(pk=identifier)
        .first()
    )
    return intent, recipient


def _relevant(intent, recipient, now):
    event, booking = intent.event, intent.event.booking
    if (
        not public_user(recipient)
        or recipient.pk not in (booking.customer_id, booking.provider_id)
        or now >= intent.deadline
    ):
        return False
    if event.kind == "change_requested":
        return (
            event.change.state == ChangeState.PENDING
            and event.change.deadline > now
            and booking.state == State.CONFIRMED
            and event.change.counterparty_id == recipient.pk
        )
    if event.kind in ("confirmed", "rescheduled"):
        return (
            booking.state == State.CONFIRMED
            and not BookingEvent.objects.filter(
                booking=booking, kind__in=("confirmed", "rescheduled"), revision__gt=event.revision
            ).exists()
        )
    return True


def _contact(recipient, channel):
    if channel == Channel.SMS:
        return (
            recipient.phone_number
            if recipient.has_verified_phone and is_iran_mobile(recipient.phone_number)
            else None
        )
    return recipient.email if recipient.has_verified_email else None


def _route(recipient):
    for channel in (Channel.SMS, Channel.EMAIL):
        destination = _contact(recipient, channel)
        if destination:
            try:
                check_delivery_configuration(channel, recipient=destination)
            except ProviderUnavailable, DeliveryKeyUnavailable:
                continue
            return channel, destination
    return None


def check_delivery_guard(request):
    try:
        # A query error is isolated in a savepoint so the worker can defer its claim.
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '2s'")
            intent, recipient = _lock(request.guard_ref)
            if (
                intent is None
                or intent.delivery_id != request.delivery_id
                or intent.state != NoticeState.QUEUED
                or not _relevant(intent, recipient, now_db())
                or _contact(recipient, request.channel) != request.recipient
            ):
                return GuardDecision.CANCEL
            return GuardDecision.SEND
    except DatabaseError:
        return GuardDecision.DEFER


def due_notices(now):
    unavailable_sms = NotificationDelivery.objects.filter(
        pk=OuterRef("delivery_id"),
        channel=Channel.SMS,
        template=BOOKING_TEMPLATE,
        state=DeliveryState.QUEUED,
        attempt_count=0,
        outcome_code="provider_unavailable",
    )
    return BookingNoticeIntent.objects.filter(next_attempt_at__lte=now).filter(
        Q(state=NoticeState.PENDING)
        | (Q(state=NoticeState.QUEUED, deadline__gt=now) & Exists(unavailable_sms))
    )


def relay_due(*, limit):
    due = list(
        due_notices(now_db()).order_by("next_attempt_at", "pk").values_list("pk", flat=True)[:limit]
    )
    return run_batch(due, relay)


def _enqueue(intent, now, channel, destination, delivery_id):
    return enqueue_notification(
        channel=channel,
        template=BOOKING_TEMPLATE,
        locale=intent.locale,
        recipient=destination,
        context=BookingMessageContext(settings.PUBLIC_SITE_ORIGIN + "/app/appointments"),
        expires_at=min(intent.deadline, now + timedelta(minutes=55)),
        correlation_id=intent.event.correlation_id,
        dedupe_key=delivery_id,
        guard_ref=intent.pk,
        delivery_id=delivery_id,
    )


def _fallback(intent, recipient, now):
    destination = _contact(recipient, Channel.EMAIL)
    if destination is None:
        return False
    # Roll back retirement if construction of the replacement fails.
    with transaction.atomic():
        check_delivery_configuration(Channel.EMAIL, recipient=destination)
        if not retire_unsubmitted_booking_sms(intent.delivery_id, intent.pk, now):
            return False
        delivery_id = uuid5(NAMESPACE_URL, f"serviceflow:booking-email:{intent.pk}")
        intent.delivery_id = _enqueue(intent, now, Channel.EMAIL, destination, delivery_id)
        intent.save(update_fields=["delivery_id"])
    return True


@transaction.atomic
def relay(identifier):
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '2s'")
    intent, recipient = _lock(identifier, skip_locked=True)
    now = now_db()
    if not intent or intent.state == NoticeState.SKIPPED or intent.next_attempt_at > now:
        return "unchanged"
    relevant = _relevant(intent, recipient, now)
    if intent.state == NoticeState.PENDING and not relevant:
        intent.state = NoticeState.SKIPPED
        intent.save(update_fields=["state"])
        return "skipped"
    if (
        relevant
        and settings.PUBLIC_SITE_ORIGIN
        and settings.NOTIFICATIONS_DISPATCH_ENABLED
        and intent.deadline > now + timedelta(seconds=30)
    ):
        try:
            if intent.state == NoticeState.QUEUED:
                if _fallback(intent, recipient, now):
                    return "replaced"
            elif route := _route(recipient):
                intent.delivery_id = _enqueue(intent, now, *route, intent.pk)
                intent.state = NoticeState.QUEUED
                intent.save(update_fields=["state", "delivery_id"])
                return "relayed"
        except ProviderUnavailable, DeliveryKeyUnavailable:
            pass
    intent.next_attempt_at = min(intent.deadline, now + PAUSE)
    intent.save(update_fields=["next_attempt_at"])
    return "deferred"
