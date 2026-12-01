import logging
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid5

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.security.redemption import lock_phone_ownership, phone_revision
from apps.accounts.security.repository import SecurityUnavailable
from apps.common.contacts import is_iran_mobile
from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.contracts import (
    DeliveryGuardRequest,
    GuardDecision,
    InvitationMessageContext,
)
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.models import Channel, NotificationDelivery, State
from apps.notifications.services import enqueue_notification

from .invitations import (
    LIVE,
    can_accept,
    current_recipient,
    eligible_recipient,
    inviter_allows,
    resolve_invitation,
)
from .models import (
    DeliveryStatus,
    Invitation,
    InvitationDeliveryIntent,
    InvitationStatus,
    Tenant,
)

LOG = logging.getLogger("serviceflow.tenants.delivery")
PAUSE = timedelta(minutes=2)
FINAL = {
    State.ACCEPTED: DeliveryStatus.ACCEPTED,
    State.FAILED: DeliveryStatus.FAILED,
    State.UNKNOWN: DeliveryStatus.UNKNOWN,
    State.CANCELLED: DeliveryStatus.CANCELLED,
    State.EXPIRED: DeliveryStatus.EXPIRED,
}


def landing_url(registered):
    origin = settings.TENANT_INVITATION_ORIGIN
    try:
        parsed = urlsplit(origin)
        if parsed.port is not None and not 0 < parsed.port <= 65535:
            return None
    except ValueError:
        return None
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or any(char.isspace() for char in origin)
        or parsed.scheme not in ("https", "http")
        or (
            parsed.scheme != "https"
            and (settings.PRODUCTION or parsed.hostname not in ("localhost", "127.0.0.1", "::1"))
        )
    ):
        return None
    return origin.rstrip("/") + ("/app/invitations" if registered else "/signup")


def delivery_recipient(invitation, digest):
    user = current_recipient(invitation.destination_phone)
    revision = phone_revision(digest)
    if user is None:
        return (
            GuardDecision.SEND
            if not invitation.bound_recipient_id and revision == invitation.issued_phone_revision
            else GuardDecision.DEFER,
            False,
        )
    if eligible_recipient(invitation, user, revision):
        return GuardDecision.SEND, True
    return GuardDecision.DEFER, False


def acquire_invitation(identifier, phone):
    digest = lock_phone_ownership(phone)[phone] if phone else None
    candidate = (
        Invitation.objects.filter(pk=identifier).values("tenant_id", "inviter__user_id").first()
    )
    if not candidate:
        return None, None
    recipient = current_recipient(phone) if phone else None
    users = [candidate["inviter__user_id"]] + ([recipient.pk] if recipient else [])
    list(User.objects.select_for_update().filter(pk__in=users).order_by("pk"))
    tenant = Tenant.objects.select_for_update().get(pk=candidate["tenant_id"])
    invitation = (
        Invitation.objects.select_for_update()
        .select_related("inviter__user")
        .get(pk=identifier, tenant=tenant)
    )
    invitation.tenant = tenant
    return invitation, digest


def invitation_guard(invitation, digest, phone):
    if (
        not invitation
        or invitation.status != InvitationStatus.PENDING
        or invitation.expires_at <= timezone.now()
        or invitation.destination_phone != phone
        or not is_iran_mobile(phone)
        or not inviter_allows(invitation.inviter, invitation.requested_role)
    ):
        return GuardDecision.CANCEL, False
    if not can_accept(invitation.tenant):
        return GuardDecision.AWAITING_APPROVAL, False
    return delivery_recipient(invitation, digest)


def check_delivery_guard(request: DeliveryGuardRequest):
    # Called inside the worker's submission-start transaction.
    if request.channel != Channel.SMS:
        return GuardDecision.CANCEL
    try:
        invitation, digest = acquire_invitation(request.guard_ref, request.recipient)
    except SecurityUnavailable:
        return GuardDecision.DEFER
    if (
        not invitation
        or not invitation.delivery_intents.filter(
            notification_id=request.delivery_id,
            status=DeliveryStatus.QUEUED,
        ).exists()
    ):
        return GuardDecision.CANCEL
    return invitation_guard(invitation, digest, request.recipient)[0]


def finish(intent, status):
    intent.status, intent.finished_at = status, timezone.now()
    intent.save(update_fields=["status", "finished_at", "updated_at"])


def wait(intent):
    intent.next_check_at = timezone.now() + PAUSE
    intent.save(update_fields=["next_check_at", "updated_at"])


@transaction.atomic
def advance_intent(identifier):
    candidate = (
        InvitationDeliveryIntent.objects.filter(pk=identifier)
        .values("invitation_id", "invitation__destination_phone")
        .first()
    )
    if not candidate:
        return
    phone = candidate["invitation__destination_phone"]
    try:
        invitation, digest = acquire_invitation(candidate["invitation_id"], phone)
    except SecurityUnavailable:
        InvitationDeliveryIntent.objects.filter(pk=identifier, status__in=LIVE).update(
            next_check_at=timezone.now() + PAUSE
        )
        return
    intent = InvitationDeliveryIntent.objects.select_for_update().get(pk=identifier)
    now = timezone.now()
    if intent.status not in LIVE or intent.next_check_at > now:
        return
    if intent.notification_id:
        delivery = NotificationDelivery.objects.filter(pk=intent.notification_id).first()
        if not delivery:
            finish(intent, DeliveryStatus.UNKNOWN)
            return
        if delivery.state not in FINAL:
            wait(intent)
            return
        can_requeue = delivery.state == State.EXPIRED or (
            delivery.state == State.CANCELLED
            and delivery.outcome_code == GuardDecision.AWAITING_APPROVAL
        )
        if (
            not can_requeue
            or delivery.attempt_count
            or invitation.expires_at <= now
            or invitation.status != InvitationStatus.PENDING
        ):
            finish(intent, FINAL[delivery.state])
            return
        intent.notification_id = None
        intent.status = DeliveryStatus.AWAITING
        intent.save(update_fields=["notification_id", "status", "updated_at"])
    if invitation.expires_at <= now:
        finish(intent, DeliveryStatus.EXPIRED)
        return
    decision, registered = invitation_guard(invitation, digest, phone)
    if decision == GuardDecision.CANCEL:
        finish(intent, DeliveryStatus.CANCELLED)
        return
    url = landing_url(registered)
    if decision != GuardDecision.SEND or not url or not settings.NOTIFICATIONS_DISPATCH_ENABLED:
        wait(intent)
        return
    next_round = intent.delivery_round + 1
    identifier = uuid5(intent.pk, str(next_round))
    try:
        delivery_id = enqueue_notification(
            channel=Channel.SMS,
            template="business_invitation_sign_in"
            if registered
            else "business_invitation_register",
            locale=invitation.locale,
            recipient=phone,
            context=InvitationMessageContext(url),
            expires_at=min(invitation.expires_at, now + timedelta(hours=1)),
            guard_ref=invitation.pk,
            dedupe_key=identifier,
            delivery_id=identifier,
        )
    except ProviderUnavailable, DeliveryKeyUnavailable:
        wait(intent)
        return
    intent.notification_id, intent.delivery_round = delivery_id, next_round
    intent.status, intent.next_check_at = DeliveryStatus.QUEUED, now + PAUSE
    intent.save(
        update_fields=["notification_id", "delivery_round", "status", "next_check_at", "updated_at"]
    )


@transaction.atomic
def expire_invitation(identifier, tenant_id):
    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    invitation = (
        Invitation.objects.select_for_update()
        .filter(
            pk=identifier,
            tenant=tenant,
            status=InvitationStatus.PENDING,
            expires_at__lte=timezone.now(),
        )
        .first()
    )
    if invitation:
        resolve_invitation(invitation, InvitationStatus.EXPIRED)
