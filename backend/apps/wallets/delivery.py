from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Subquery

from apps.accounts.services.authentication import public_user
from apps.notifications.contracts import (
    FINANCIAL_TEMPLATE,
    DeliveryKeyUnavailable,
    FinancialNoticeContext,
    FinancialNoticePurpose,
    GuardDecision,
    ProviderUnavailable,
)
from apps.notifications.services import Channel, enqueue_notification
from apps.tenants.models import Membership, MemberStatus, Role, Tenant

from .eligibility import overdue
from .models import CompensationObligation, NoticePurpose, NoticeState, WalletNoticeIntent
from .policy import now_db

User = get_user_model()
CUSTOMER_PURPOSES = (
    NoticePurpose.REFUND,
    NoticePurpose.CUSTOMER_ASSESSMENT,
    NoticePurpose.CREDITED,
)


def _owner(tenant_id):
    return Membership.objects.filter(
        tenant_id=tenant_id, role=Role.OWNER, status=MemberStatus.ACTIVE
    ).values("user_id")


def overdue_to_notify(now):
    current_notices = WalletNoticeIntent.objects.filter(
        operation=OuterRef("assessment_id"),
        purpose=NoticePurpose.OVERDUE,
        recipient_id=OuterRef("current_owner_id"),
    )
    return (
        CompensationObligation.objects.filter(settled_at__isnull=True, due_at__lte=now)
        .annotate(current_owner_id=Subquery(_owner(OuterRef("tenant_id"))[:1]))
        .filter(current_owner_id__isnull=False)
        .filter(~Exists(current_notices))
        .order_by("due_at", "id")
    )


def due_notices(now):
    return WalletNoticeIntent.objects.filter(
        state=NoticeState.PENDING, next_attempt_at__lte=now
    ).order_by("next_attempt_at", "id")


def _timeout():
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL statement_timeout = '5s'")


@transaction.atomic
def queue_overdue(obligation_id):
    _timeout()
    scope = CompensationObligation.objects.filter(pk=obligation_id).values("tenant_id").first()
    if scope is None:
        return "unchanged"
    tenant = (
        Tenant.objects.select_for_update(skip_locked=True).filter(pk=scope["tenant_id"]).first()
    )
    if tenant is None:
        return "deferred"
    obligation = CompensationObligation.objects.select_related("assessment").get(pk=obligation_id)
    now = now_db()
    if obligation.settled_at or obligation.due_at > now:
        return "unchanged"
    owner_id = _owner(tenant.pk).values_list("user_id", flat=True).first()
    if owner_id is None:
        return "deferred"
    locale = (
        WalletNoticeIntent.objects.filter(
            operation=obligation.assessment,
            recipient_id=owner_id,
            purpose__in=(NoticePurpose.OWNER_ASSESSMENT, NoticePurpose.OWNER_NEGATIVE),
        )
        .values_list("locale", flat=True)
        .first()
    )
    _, created = WalletNoticeIntent.objects.get_or_create(
        operation=obligation.assessment,
        recipient_id=owner_id,
        purpose=NoticePurpose.OVERDUE,
        defaults={
            "obligation": obligation,
            "locale": locale or "fa",
            "due_at": obligation.due_at,
            "expires_at": now + timedelta(hours=24),
            "next_attempt_at": now,
        },
    )
    return "created" if created else "unchanged"


def _locked_notice(identifier):
    scope = (
        WalletNoticeIntent.objects.filter(pk=identifier)
        .values("recipient_id", "operation__wallet__tenant_id")
        .first()
    )
    if not scope:
        return None, None
    recipient = (
        User.objects.select_for_update(skip_locked=True).filter(pk=scope["recipient_id"]).first()
    )
    if recipient is None:
        return None, None
    tenant = (
        Tenant.objects.select_for_update(skip_locked=True)
        .filter(pk=scope["operation__wallet__tenant_id"])
        .first()
    )
    if tenant is None:
        return None, None
    intent = (
        WalletNoticeIntent.objects.select_for_update(skip_locked=True).filter(pk=identifier).first()
    )
    return intent, recipient


def _relevant(intent, recipient, now):
    if not public_user(recipient) or not intent.due_at <= now < intent.expires_at:
        return False
    operation = intent.operation
    if intent.purpose in CUSTOMER_PURPOSES:
        return operation.counterparty.user_id == recipient.pk and (
            intent.purpose != NoticePurpose.CUSTOMER_ASSESSMENT
            or (intent.obligation_id is not None and intent.obligation.settled_at is None)
        )
    tenant_id = operation.wallet.tenant_id
    if not _owner(tenant_id).filter(user_id=recipient.pk).exists():
        return False
    if intent.purpose == NoticePurpose.REOPENED:
        return not overdue(tenant_id, now).exists()
    obligation = intent.obligation
    if obligation is None or obligation.settled_at is not None:
        return False
    if intent.purpose == NoticePurpose.OVERDUE:
        return obligation.due_at <= now
    if intent.purpose == NoticePurpose.REMINDER:
        return obligation.due_at - timedelta(hours=6) <= now < obligation.due_at
    return True


@transaction.atomic
def relay(identifier):
    _timeout()
    intent, recipient = _locked_notice(identifier)
    now = now_db()
    if not intent or intent.state != NoticeState.PENDING or intent.next_attempt_at > now:
        return "unchanged"
    if not _relevant(intent, recipient, now):
        intent.state = NoticeState.SKIPPED
        intent.save(update_fields=["state"])
        return "skipped"
    expires = min(intent.expires_at, now + timedelta(minutes=45))
    if (
        settings.NOTIFICATIONS_DISPATCH_ENABLED
        and settings.PUBLIC_SITE_ORIGIN
        and recipient.has_verified_email
        and expires > now + timedelta(seconds=30)
    ):
        path = (
            "/app/wallet"
            if intent.purpose in CUSTOMER_PURPOSES
            else f"/app/businesses/{intent.operation.wallet.tenant_id}"
        )
        try:
            intent.delivery_id = enqueue_notification(
                template=FINANCIAL_TEMPLATE,
                channel=Channel.EMAIL,
                locale=intent.locale,
                recipient=recipient.email,
                context=FinancialNoticeContext(
                    FinancialNoticePurpose(intent.purpose), settings.PUBLIC_SITE_ORIGIN + path
                ),
                expires_at=expires,
                correlation_id=intent.operation.correlation_id,
                guard_ref=intent.pk,
                dedupe_key=intent.pk,
                delivery_id=intent.pk,
            )
        except ProviderUnavailable, DeliveryKeyUnavailable:
            pass
        else:
            intent.state = NoticeState.QUEUED
            intent.save(update_fields=["state", "delivery_id"])
            return "relayed"
    intent.next_attempt_at = min(intent.expires_at, now + timedelta(minutes=1))
    intent.save(update_fields=["next_attempt_at"])
    return "deferred"


def check_delivery_guard(request):
    _timeout()
    intent, recipient = _locked_notice(request.guard_ref)
    if intent is None:
        return GuardDecision.DEFER
    now = now_db()
    if (
        intent.state != NoticeState.QUEUED
        or intent.delivery_id != request.delivery_id
        or request.channel != Channel.EMAIL
        or not recipient.has_verified_email
        or recipient.email != request.recipient
        or not _relevant(intent, recipient, now)
    ):
        return GuardDecision.CANCEL
    return GuardDecision.SEND
