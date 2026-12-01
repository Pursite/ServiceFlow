from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction

from apps.accounts.services.authentication import public_user
from apps.common.contacts import is_iran_mobile
from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.contracts import BOOKING_TEMPLATE, BookingMessageContext, GuardDecision
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.models import Channel
from apps.notifications.services import check_delivery_configuration, enqueue_notification

from .models import Booking, BookingNoticeIntent, ChangeState, NoticeState, State
from .services import now_db

PAUSE = timedelta(minutes=2)


def _lock(identifier):
    candidate = (
        BookingNoticeIntent.objects.filter(pk=identifier)
        .values_list("recipient_id", "event__booking_id")
        .first()
    )
    if not candidate:
        return None, None
    recipient = get_user_model().objects.select_for_update().get(pk=candidate[0])
    Booking.objects.select_for_update().get(pk=candidate[1])
    intent = (
        BookingNoticeIntent.objects.select_for_update(of=("self",))
        .select_related(
            "event__booking",
            "event__change",
        )
        .get(pk=identifier)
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
        return booking.state == State.CONFIRMED and booking.starts_at == event.next_start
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


def relay_due(*, limit):
    due = list(
        BookingNoticeIntent.objects.filter(
            state=NoticeState.PENDING,
            next_attempt_at__lte=now_db(),
        )
        .order_by("next_attempt_at", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    for identifier in due:
        relay(identifier)


@transaction.atomic
def relay(identifier):
    intent, recipient = _lock(identifier)
    now = now_db()
    if not intent or intent.state != NoticeState.PENDING or intent.next_attempt_at > now:
        return
    if not _relevant(intent, recipient, now):
        intent.state = NoticeState.SKIPPED
        intent.save(update_fields=["state"])
        return
    origin = settings.PUBLIC_SITE_ORIGIN
    route = _route(recipient) if origin and settings.NOTIFICATIONS_DISPATCH_ENABLED else None
    if route and intent.deadline > now + timedelta(seconds=30):
        channel, destination = route
        try:
            intent.delivery_id = enqueue_notification(
                channel=channel,
                template=BOOKING_TEMPLATE,
                locale=intent.locale,
                recipient=destination,
                context=BookingMessageContext(origin + "/app/appointments"),
                expires_at=min(intent.deadline, now + timedelta(minutes=55)),
                correlation_id=intent.event.correlation_id,
                dedupe_key=intent.pk,
                guard_ref=intent.pk,
                delivery_id=intent.pk,
            )
        except ProviderUnavailable, DeliveryKeyUnavailable:
            pass
        else:
            intent.state = NoticeState.QUEUED
            intent.save(update_fields=["state", "delivery_id"])
            return
    intent.next_attempt_at = min(intent.deadline, now + PAUSE)
    intent.save(update_fields=["next_attempt_at"])
