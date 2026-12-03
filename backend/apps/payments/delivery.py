from datetime import timedelta
from time import monotonic

from django.conf import settings
from django.db import transaction

from apps.accounts.models import User
from apps.accounts.services.authentication import public_user
from apps.notifications.contracts import (
    PAYMENT_TEMPLATE,
    FinancialNoticeContext,
    FinancialNoticePurpose,
    GuardDecision,
    ProviderUnavailable,
)
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.models import Channel
from apps.notifications.services import enqueue_notification
from apps.tenants.models import Membership, Role, Tenant
from apps.wallets.policy import now_db

from .models import Disposition, PaymentNoticeIntent
from .services import _timeout


def _locked(identifier):
    scope = (
        PaymentNoticeIntent.objects.filter(pk=identifier)
        .values("recipient_id", "application__intent__tenant_id", "application__intent__booking_id")
        .first()
    )
    if not scope:
        return None, None
    recipient = (
        User.objects.select_for_update(skip_locked=True).filter(pk=scope["recipient_id"]).first()
    )
    if recipient is None:
        return None, None
    tenant_id = scope["application__intent__tenant_id"]
    if tenant_id and not scope["application__intent__booking_id"]:
        if Tenant.objects.select_for_update(skip_locked=True).filter(pk=tenant_id).first() is None:
            return None, None
    intent = (
        PaymentNoticeIntent.objects.select_for_update(skip_locked=True)
        .filter(pk=identifier)
        .first()
    )
    return intent, recipient


def _relevant(intent, recipient, now):
    target = intent.application.intent
    if (
        not public_user(recipient)
        or not recipient.has_verified_email
        or not intent.due_at <= now < intent.expires_at
    ):
        return False
    if target.payer_id != recipient.pk:
        return False
    if intent.application.disposition == Disposition.TOP_UP and target.tenant_id:
        return Membership.objects.filter(
            tenant_id=target.tenant_id, user=recipient, role=Role.OWNER
        ).exists()
    return True


@transaction.atomic
def relay(identifier):
    _timeout()
    intent, recipient = _locked(identifier)
    now = now_db()
    if not intent or intent.delivery_id or not _relevant(intent, recipient, now):
        return False
    if not settings.NOTIFICATIONS_DISPATCH_ENABLED or not settings.PUBLIC_SITE_ORIGIN:
        return False
    app = intent.application
    purpose = (
        FinancialNoticePurpose.TOP_UP
        if app.disposition == Disposition.TOP_UP
        else FinancialNoticePurpose.BOOKING_RETURN
    )
    try:
        intent.delivery_id = enqueue_notification(
            template=PAYMENT_TEMPLATE,
            channel=Channel.EMAIL,
            locale=app.intent.locale,
            recipient=recipient.email,
            context=FinancialNoticeContext(
                purpose, settings.PUBLIC_SITE_ORIGIN + f"/app/payments/{app.intent_id}"
            ),
            expires_at=min(intent.expires_at, now + timedelta(minutes=45)),
            correlation_id=app.intent.correlation_id,
            guard_ref=intent.pk,
            dedupe_key=intent.pk,
            delivery_id=intent.pk,
        )
    except ProviderUnavailable, DeliveryKeyUnavailable:
        return False
    intent.save(update_fields=["delivery_id"])
    return True


def relay_due(limit, stop):
    if not settings.NOTIFICATIONS_DISPATCH_ENABLED:
        return 0
    now = now_db()
    ids = list(
        PaymentNoticeIntent.objects.filter(
            due_at__lte=now, expires_at__gt=now, delivery_id__isnull=True
        )
        .order_by("due_at", "id")
        .values_list("pk", flat=True)[:limit]
    )
    relayed = 0
    for identifier in ids:
        if monotonic() >= stop:
            break
        if relay(identifier):
            relayed += 1
        else:
            PaymentNoticeIntent.objects.filter(pk=identifier, delivery_id__isnull=True).update(
                due_at=now + timedelta(minutes=2)
            )
    return relayed


def check_delivery_guard(request):
    _timeout()
    intent, recipient = _locked(request.guard_ref)
    if intent is None:
        return GuardDecision.DEFER
    if (
        intent.delivery_id != request.delivery_id
        or request.channel != Channel.EMAIL
        or request.recipient != recipient.email
        or not _relevant(intent, recipient, now_db())
    ):
        return GuardDecision.CANCEL
    return GuardDecision.SEND
