from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from apps.notifications.contracts import NoticeMessageContext, OtpMessageContext
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.management.commands.dispatch_notifications import reserve_dispatch_batch
from apps.notifications.models import NotificationDedupe, NotificationDelivery
from apps.notifications.services import NotificationDedupeConflict, enqueue_notification
from django.db import connections, transaction
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("notification_keys")]


def notice(**kwargs):
    return {
        "channel": "email",
        "template": "security_notice",
        "locale": "en",
        "recipient": "synthetic@example.invalid",
        "context": NoticeMessageContext(),
        "expires_at": timezone.now() + timedelta(minutes=5),
        **kwargs,
    }


def test_enqueue_joins_caller_rollback(serviceflow_db):
    with pytest.raises(RuntimeError, match="rollback"):
        with transaction.atomic():
            identifier = enqueue_notification(**notice(dedupe_key=uuid4()))
            assert NotificationDelivery.objects.filter(pk=identifier).exists()
            raise RuntimeError("rollback")
    assert not NotificationDelivery.objects.exists()
    assert not NotificationDedupe.objects.exists()


def test_dedupe_conflicts_on_recipient_and_content_and_survives_purge(serviceflow_db, settings):
    request = notice(dedupe_key=uuid4())
    first = enqueue_notification(**request)
    assert enqueue_notification(**{**request, "recipient": "Synthetic@EXAMPLE.INVALID"}) == first
    for different in (
        {"recipient": "other@example.invalid"},
        {"context": NoticeMessageContext(app_name="Other Branding")},
        {"delivery_id": uuid4()},
        {"locale": "fa"},
    ):
        with pytest.raises(NotificationDedupeConflict):
            enqueue_notification(**{**request, **different})
    NotificationDelivery.objects.filter(pk=first).delete()
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "v2"
    assert enqueue_notification(**request) == first
    assert not NotificationDelivery.objects.exists()
    settings.NOTIFICATIONS_DEDUPE_KEYS.pop("v1")
    with pytest.raises(DeliveryKeyUnavailable):
        enqueue_notification(**request)
    assert NotificationDedupe.objects.count() == 1


def test_different_otp_contents_cannot_share_a_dedupe_key(serviceflow_db):
    request = notice(
        channel="sms",
        template="phone_login",
        recipient="+12025550123",
        context=OtpMessageContext("012345", 5),
        guard_ref=uuid4(),
        dedupe_key=uuid4(),
    )
    enqueue_notification(**request)
    with pytest.raises(NotificationDedupeConflict):
        enqueue_notification(**{**request, "context": OtpMessageContext("543210", 5)})
    assert NotificationDelivery.objects.count() == 1


def test_concurrent_duplicate_enqueues_and_dispatch_claims(notifications_commit_db):
    request = notice(dedupe_key=uuid4())

    def enqueue():
        try:
            return enqueue_notification(**request)
        finally:
            connections.close_all()

    def reserve():
        try:
            return reserve_dispatch_batch()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda _: enqueue(), range(4)))
        reservations = list(pool.map(lambda _: reserve(), range(4)))
    assert len(set(ids)) == 1
    assert sum(reservations, []) == ids[:1]
    assert NotificationDelivery.objects.count() == 1
