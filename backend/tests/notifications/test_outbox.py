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


def test_historical_v1_replay_after_purge_without_any_default(serviceflow_db, settings):
    from apps.notifications.crypto import request_fingerprint, transport_payload
    from apps.notifications.rendering import render_email

    request = notice(dedupe_key=uuid4(), guard_ref=None, correlation_id=uuid4())
    identifier = uuid4()
    historical = NotificationDelivery(
        id=identifier,
        channel=request["channel"],
        template=request["template"],
        locale=request["locale"],
        correlation_id=request["correlation_id"],
        expires_at=request["expires_at"],
        provider_route="smtp-email",
    )
    message = render_email(
        delivery_id=identifier,
        destination=request["recipient"],
        template=request["template"],
        locale=request["locale"],
        app_name=request["context"].app_name,
    )
    NotificationDedupe.objects.create(
        key=request["dedupe_key"],
        delivery_id=identifier,
        fingerprint_version=1,
        key_id="v1",
        digest=request_fingerprint(
            historical,
            transport_payload(message),
            keys=settings.NOTIFICATIONS_DEDUPE_KEYS,
            key_id="v1",
            version=1,
        ),
    )
    settings.EMAIL_ENABLED = False
    assert enqueue_notification(**request) == identifier
    assert not NotificationDelivery.objects.exists()
    with pytest.raises(NotificationDedupeConflict):
        enqueue_notification(**{**request, "recipient": "other@example.invalid"})
    with pytest.raises(NotificationDedupeConflict):
        enqueue_notification(**request, delivery_id=uuid4())
    settings.NOTIFICATIONS_DEDUPE_KEYS = {}
    with pytest.raises(DeliveryKeyUnavailable):
        enqueue_notification(**request)


def synthetic_registry(initial, marker, *, keep=()):
    from dataclasses import replace

    from apps.notifications.contracts import ApprovedSMSTemplate
    from apps.notifications.registry import configured_profile

    default = initial.defaults["sms"]
    config = replace(default.config, sender_id=marker)
    registration = replace(
        default.registration,
        family="fixture-sms",
        identity=lambda config: [config.sender_id],
        prepare=lambda config, message, context: replace(
            message,
            text=None,
            approved_template=ApprovedSMSTemplate(config.sender_id, (("code", context.code),)),
        ),
    )
    profile = configured_profile(registration, config, mode="test")
    registry = replace(
        initial,
        defaults={**initial.defaults, "sms": profile},
        profiles={profile.route: profile, **{old.route: old for old in keep}},
    )
    return registry, profile


def otp_request():
    return notice(
        channel="sms",
        template="phone_login",
        locale="fa",
        recipient="+12025550123",
        context=OtpMessageContext("012345", 5),
        guard_ref=uuid4(),
        dedupe_key=uuid4(),
    )


def test_v2_replay_uses_logical_content_and_preserves_prepared_envelope(serviceflow_db, settings):
    from apps.notifications.crypto import decrypt_message

    initial = settings.NOTIFICATION_PROVIDERS
    settings.NOTIFICATION_PROVIDERS, old = synthetic_registry(initial, "fixture-one")
    request = otp_request()
    first = enqueue_notification(**request)
    row = NotificationDelivery.objects.get(pk=first)
    assert row.provider_route == old.route and row.envelope_version == 1
    assert NotificationDedupe.objects.get(pk=request["dedupe_key"]).fingerprint_version == 2
    original = decrypt_message(row, keys=settings.AUTH_DELIVERY_KEYS)
    assert original.approved_template.provider_template_id == "fixture-one"
    settings.NOTIFICATION_PROVIDERS, new = synthetic_registry(initial, "fixture-two", keep=[old])
    assert enqueue_notification(**request) == first
    fresh = enqueue_notification(**{**request, "dedupe_key": uuid4()})
    assert NotificationDelivery.objects.get(pk=fresh).provider_route == new.route
    row.refresh_from_db()
    assert decrypt_message(row, keys=settings.AUTH_DELIVERY_KEYS) == original
    row.delete()
    settings.SMS_ENABLED = False
    assert enqueue_notification(**request) == first
    with pytest.raises(NotificationDedupeConflict):
        enqueue_notification(**{**request, "context": OtpMessageContext("654321", 5)})


def test_concurrent_replay_across_two_defaults_uses_one_identity(
    notifications_commit_db, settings, monkeypatch
):
    from contextvars import ContextVar
    from threading import Barrier

    from apps.notifications import services

    registries = [
        synthetic_registry(settings.NOTIFICATION_PROVIDERS, marker)[0]
        for marker in ("fixture-one", "fixture-two")
    ]
    selection = ContextVar("registry")
    monkeypatch.setattr(services, "current_registry", selection.get)
    barrier = Barrier(2, timeout=5)
    request = otp_request()

    def queue(registry):
        try:
            selection.set(registry)
            barrier.wait()
            return enqueue_notification(**request)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(queue, registries, timeout=12)
    assert first == second
    assert NotificationDelivery.objects.get(pk=first).provider_route in {
        registry.defaults["sms"].route for registry in registries
    }
    assert NotificationDelivery.objects.count() == NotificationDedupe.objects.count() == 1
