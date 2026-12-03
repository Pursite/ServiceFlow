import hmac
import logging
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .contracts import (
    BOOKING_TEMPLATE,
    FINANCIAL_TEMPLATE,
    INVITATION_TEMPLATES,
    PAYMENT_TEMPLATE,
    BookingMessageContext,
    DeliveryKeyUnavailable,
    EmailTemplate,
    FinancialNoticeContext,
    InvitationMessageContext,
    NoticeMessageContext,
    OtpMessageContext,
)
from .crypto import (
    FINGERPRINT_VERSION,
    FORMAT_VERSION,
    encrypt_payload,
    request_fingerprint,
    transport_payload,
)
from .models import Channel, Locale, NotificationDedupe, NotificationDelivery
from .registry import CapabilityRequest, current_registry
from .rendering import (
    render_booking_message,
    render_email,
    render_financial_message,
    render_invitation_sms,
    render_sms,
)
from .worker import retire_unsubmitted_booking_sms as retire_unsubmitted_booking_sms

# These were the only route identities emitted by the original fingerprint writer.
LEGACY_ROUTES = {
    Channel.SMS: ("fake-sms", "twilio-sms"),
    Channel.EMAIL: ("file-email", "test-email", "smtp-email"),
}


class NotificationDedupeConflict(Exception):
    def __init__(self):
        super().__init__("This notification dedupe key is already bound to a different request.")


def _build_message(delivery, recipient, context):
    common = {
        "delivery_id": delivery.id,
        "destination": recipient,
        "template": delivery.template,
        "locale": delivery.locale,
        "app_name": context.app_name,
    }
    if isinstance(context, BookingMessageContext):
        return render_booking_message(
            **common, appointments_url=context.appointments_url, channel=delivery.channel
        )
    if isinstance(context, FinancialNoticeContext):
        return render_financial_message(**common, context=context)
    if isinstance(context, InvitationMessageContext):
        return render_invitation_sms(**common, landing_url=context.landing_url)
    if delivery.channel == Channel.EMAIL and delivery.template == EmailTemplate.SECURITY_NOTICE:
        if not isinstance(context, NoticeMessageContext):
            raise ValueError("Security notice requires its typed context.")
        return render_email(**common)
    if not isinstance(context, OtpMessageContext):
        raise ValueError("OTP notification requires its typed context.")
    common.update(code=context.code, expiration_minutes=context.expiration_minutes)
    if delivery.channel == Channel.SMS:
        return render_sms(**common)
    return render_email(**common)


def _verify_dedupe(existing, delivery, payload, explicit_id):
    if explicit_id and delivery.id != existing.delivery_id:
        raise NotificationDedupeConflict()
    original_route = delivery.provider_route
    candidates = (
        LEGACY_ROUTES[delivery.channel]
        if existing.fingerprint_version == FORMAT_VERSION
        else (original_route,)
    )
    try:
        matched = False
        for route in candidates:
            delivery.provider_route = route
            digest = request_fingerprint(
                delivery,
                payload,
                keys=settings.NOTIFICATIONS_DEDUPE_KEYS,
                key_id=existing.key_id,
                version=existing.fingerprint_version,
            )
            matched |= hmac.compare_digest(digest, existing.digest)
    except DeliveryKeyUnavailable:
        logging.getLogger("serviceflow.notifications.dedupe_key_unavailable").warning(
            "A notification fingerprint key is unavailable."
        )
        raise
    finally:
        delivery.provider_route = original_route
    if not matched:
        raise NotificationDedupeConflict()
    return existing.delivery_id


def check_delivery_configuration(
    channel, *, recipient=None, region=None, template=None, locale=None
):
    """Check configured delivery prerequisites without contacting a provider."""
    current_registry().default(channel, CapabilityRequest(recipient, region, template, locale))
    key = settings.AUTH_DELIVERY_KEYS.get(settings.AUTH_DELIVERY_ACTIVE_KEY_ID)
    if not isinstance(key, bytes) or len(key) != 32:
        raise DeliveryKeyUnavailable()


def enqueue_notification(
    *,
    channel,
    template,
    locale,
    recipient,
    context,
    expires_at,
    correlation_id=None,
    dedupe_key=None,
    guard_ref=None,
    delivery_id=None,
) -> UUID:
    """Persist a sealed notification in the caller's transaction. The dispatcher sends it later."""
    if channel not in Channel.values or locale not in (Locale.ENGLISH, Locale.PERSIAN):
        raise ValueError("Unsupported notification channel or locale.")
    if any(
        value is not None and not isinstance(value, UUID)
        for value in (correlation_id, dedupe_key, guard_ref, delivery_id)
    ):
        raise ValueError("Notification references must be UUIDs.")
    booking = isinstance(context, BookingMessageContext)
    if (
        booking != (template == BOOKING_TEMPLATE)
        or booking
        and (guard_ref is None or dedupe_key is None)
    ):
        raise ValueError("Booking delivery requires its typed context, guard and dedupe key.")
    financial = isinstance(context, FinancialNoticeContext)
    if financial != (template in (FINANCIAL_TEMPLATE, PAYMENT_TEMPLATE)) or (
        financial and (channel != Channel.EMAIL or guard_ref is None or dedupe_key is None)
    ):
        raise ValueError("Financial notices require a typed email, guard and dedupe key.")
    invitation = isinstance(context, InvitationMessageContext)
    if invitation != (template in INVITATION_TEMPLATES):
        raise ValueError("Invitation template requires its typed context.")
    if invitation and (channel != Channel.SMS or guard_ref is None or dedupe_key is None):
        raise ValueError("Invitation delivery requires SMS, a guard and a dedupe key.")
    if not isinstance(
        context,
        (
            OtpMessageContext,
            NoticeMessageContext,
            InvitationMessageContext,
            BookingMessageContext,
            FinancialNoticeContext,
        ),
    ):
        raise ValueError("A typed notification context is required.")
    if isinstance(context, OtpMessageContext) and guard_ref is None:
        raise ValueError("OTP notifications require a guard reference.")
    if isinstance(context, NoticeMessageContext) and guard_ref is not None:
        raise ValueError("Security notices are not OTP challenges.")
    now = timezone.now()
    if not isinstance(expires_at, datetime) or timezone.is_naive(expires_at):
        raise ValueError("Notification expiry must include a timezone.")
    maximum = (
        timedelta(minutes=5)
        if guard_ref is not None and not (invitation or booking or financial)
        else timedelta(hours=1)
    )
    if expires_at > now + maximum:
        raise ValueError("Notification expiry is outside the allowed lifetime.")

    delivery = NotificationDelivery(
        id=delivery_id or uuid4(),
        channel=channel,
        template=template,
        locale=locale,
        correlation_id=correlation_id,
        guard_ref=guard_ref,
        created_at=now,
        expires_at=expires_at,
        next_attempt_at=now,
    )
    logical_message = _build_message(delivery, recipient, context)
    logical_payload = transport_payload(logical_message)
    with transaction.atomic():
        if dedupe_key is not None:
            existing = NotificationDedupe.objects.filter(pk=dedupe_key).first()
            if existing is not None:
                return _verify_dedupe(existing, delivery, logical_payload, delivery_id is not None)
        if expires_at <= now:
            raise ValueError("Notification has already expired.")
        profile = current_registry().default(
            channel,
            CapabilityRequest(logical_message.destination, template=template, locale=locale),
        )
        delivery.provider_route = profile.route
        prepared = profile.prepare_message(logical_message, context)
        payload = transport_payload(prepared)
        if dedupe_key is not None:
            key_id = settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID
            digest = request_fingerprint(
                delivery,
                logical_payload,
                keys=settings.NOTIFICATIONS_DEDUPE_KEYS,
                key_id=key_id,
                version=FINGERPRINT_VERSION,
            )
            try:
                with transaction.atomic():
                    NotificationDedupe.objects.create(
                        key=dedupe_key,
                        delivery_id=delivery.id,
                        fingerprint_version=FINGERPRINT_VERSION,
                        key_id=key_id,
                        digest=digest,
                    )
            except IntegrityError:
                existing = NotificationDedupe.objects.filter(pk=dedupe_key).first()
                if existing is None:
                    raise
                return _verify_dedupe(existing, delivery, logical_payload, delivery_id is not None)
        envelope = encrypt_payload(
            delivery,
            payload,
            keys=settings.AUTH_DELIVERY_KEYS,
            key_id=settings.AUTH_DELIVERY_ACTIVE_KEY_ID,
        )
        delivery.envelope_version = envelope.version
        delivery.key_id = envelope.key_id
        delivery.nonce = envelope.nonce
        delivery.ciphertext = envelope.ciphertext
        delivery.save(force_insert=True)
    return delivery.id
