from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from apps.notifications import worker
from apps.notifications.contracts import DeliveryOutcome, GuardDecision, NoticeMessageContext
from apps.notifications.crypto import DeliveryKeyUnavailable, InvalidPayload
from apps.notifications.models import NotificationDelivery, State
from apps.notifications.services import enqueue_notification
from django.core import mail
from django.db import transaction
from django.utils import timezone


@pytest.mark.parametrize(
    ("error", "code", "expected_state"),
    [
        (DeliveryKeyUnavailable, "delivery_key_unavailable", None),
        (InvalidPayload, "invalid_payload", State.FAILED),
    ],
)
def test_envelope_failure_stops_before_guard_or_provider(monkeypatch, error, code, expected_state):
    delivery = object()
    monkeypatch.setattr(worker, "_claim", Mock(return_value=delivery))
    monkeypatch.setattr(worker, "decrypt_message", Mock(side_effect=error))
    resolution = Mock()
    monkeypatch.setattr(worker, "_resolve_claim", resolution)
    guard, route = Mock(), Mock()
    worker.process_delivery(uuid4(), check_guard=guard, resolve_provider=route)
    kwargs = {"code": code, "alert": True}
    if expected_state is not None:
        kwargs["state"] = expected_state
    resolution.assert_called_once_with(delivery, **kwargs)
    guard.assert_not_called()
    route.assert_not_called()


def test_local_route_refuses_real_providers(settings):
    from apps.notifications.contracts import ProviderUnavailable
    from apps.notifications.registry import provider_for_route

    for route in ("smtp-email", "twilio-sms", "test-email", "fake-sms"):
        with pytest.raises(ProviderUnavailable):
            provider_for_route(route)
    assert provider_for_route(settings.NOTIFICATION_PROVIDERS.defaults["sms"].route)


def test_celery_task_checks_flag_and_accepts_only_uuid(settings, monkeypatch):
    from apps.notifications.tasks import TASK_NAME
    from config.celery import app

    operation = Mock()
    monkeypatch.setattr(worker, "process_delivery", operation)
    task = app.tasks[TASK_NAME]
    identifier = uuid4()
    settings.NOTIFICATIONS_DISPATCH_ENABLED = False
    task.run(str(identifier))
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    task.run("not a uuid")
    operation.assert_not_called()
    task.run(str(identifier))
    assert operation.call_args.args == (identifier,)


def notice():
    return enqueue_notification(
        channel="email",
        template="security_notice",
        locale="en",
        recipient="synthetic@example.invalid",
        context=NoticeMessageContext(),
        expires_at=timezone.now() + timedelta(minutes=3),
    )


def ready(identifier):
    NotificationDelivery.objects.filter(pk=identifier).update(next_attempt_at=timezone.now())


@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_missing_key_defers_and_key_restore_sends_without_duplicate(settings):
    identifier = notice()
    settings.AUTH_DELIVERY_KEYS = {"v2": b"b" * 32}
    guard = Mock(return_value=GuardDecision.SEND)
    worker.process_delivery(identifier, check_guard=guard)
    row = NotificationDelivery.objects.get(pk=identifier)
    assert row.state == State.QUEUED and row.outcome_code == "delivery_key_unavailable"
    assert row.ciphertext and row.attempt_count == 0 and not row.attempts.exists()
    settings.AUTH_DELIVERY_KEYS["v1"] = b"a" * 32
    ready(identifier)
    initial = len(getattr(mail, "outbox", []))
    worker.process_delivery(identifier, check_guard=guard)
    worker.process_delivery(identifier, check_guard=guard)
    row.refresh_from_db()
    assert row.state == State.ACCEPTED and row.ciphertext is None
    assert row.attempts.count() == 1 and len(mail.outbox) == initial + 1
    guard.assert_not_called()


@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_invalid_ciphertext_terminates_and_scrubs_without_attempt():
    identifier = notice()
    row = NotificationDelivery.objects.get(pk=identifier)
    ciphertext = bytes(row.ciphertext)
    NotificationDelivery.objects.filter(pk=identifier).update(
        ciphertext=bytes([ciphertext[0] ^ 1]) + ciphertext[1:]
    )
    provider = Mock()
    worker.process_delivery(identifier, check_guard=Mock(), resolve_provider=provider)
    row.refresh_from_db()
    assert row.state == State.FAILED and row.outcome_code == "invalid_payload"
    assert row.ciphertext is row.nonce is row.key_id is None and row.attempt_count == 0
    provider.assert_not_called()


class ScriptedProvider:
    def __init__(self, outcomes, *, idempotency_window=None):
        self.outcomes = iter(outcomes)
        self.idempotency_window = idempotency_window
        self.supports_idempotency = idempotency_window is not None
        self.calls = []

    def send(self, message):
        assert not transaction.get_connection().in_atomic_block
        self.calls.append(message.delivery_id)
        return next(self.outcomes)


@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_prestart_and_poststart_crash_have_different_recovery():
    identifier = notice()
    provider = ScriptedProvider([DeliveryOutcome.ACCEPTED])
    first = worker._claim(identifier)
    NotificationDelivery.objects.filter(pk=identifier).update(worker_until=timezone.now())
    worker.reap_expired()

    second = worker._claim(identifier)
    assert second.worker_token != first.worker_token
    assert worker._mark_started(first, provider) is None
    assert worker._mark_started(second, provider) is not None
    NotificationDelivery.objects.filter(pk=identifier).update(worker_until=timezone.now())
    worker.reap_expired()
    worker.process_delivery(identifier, check_guard=Mock(), resolve_provider=lambda _: provider)

    row = NotificationDelivery.objects.get(pk=identifier)
    attempt = row.attempts.get()
    assert row.state == State.UNKNOWN and row.ciphertext is None
    assert attempt.started_at and attempt.outcome == DeliveryOutcome.UNKNOWN
    assert provider.calls == []


@pytest.mark.parametrize("idempotent", [False, True])
@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_unknown_outcome_retries_only_under_stable_provider_guarantee(idempotent):
    identifier = notice()
    provider = ScriptedProvider(
        [DeliveryOutcome.UNKNOWN, DeliveryOutcome.ACCEPTED],
        idempotency_window=timedelta(minutes=2) if idempotent else None,
    )
    worker.process_delivery(identifier, check_guard=Mock(), resolve_provider=lambda _: provider)
    ready(identifier)
    worker.process_delivery(identifier, check_guard=Mock(), resolve_provider=lambda _: provider)
    row = NotificationDelivery.objects.get(pk=identifier)
    if idempotent:
        assert row.state == State.ACCEPTED and provider.calls == [identifier, identifier]
        assert set(row.attempts.values_list("idempotency_key", flat=True)) == {identifier}
    else:
        assert row.state == State.UNKNOWN and provider.calls == [identifier]


@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_retry_backoff_and_maximum_attempts():
    identifier = notice()
    provider = ScriptedProvider([DeliveryOutcome.RETRYABLE_REJECTION] * 3)
    for number in range(1, 4):
        worker.process_delivery(identifier, check_guard=Mock(), resolve_provider=lambda _: provider)
        row = NotificationDelivery.objects.get(pk=identifier)
        assert row.attempt_count == number
        if number < 3:
            assert row.state == State.QUEUED
            assert row.next_attempt_at > timezone.now()
            worker.process_delivery(
                identifier, check_guard=Mock(), resolve_provider=lambda _: provider
            )
            assert len(provider.calls) == number
            ready(identifier)
    assert row.state == State.FAILED and row.ciphertext is None


@pytest.mark.parametrize("retry_delivery", [False, True])
@pytest.mark.postgresql
@pytest.mark.redis
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_native_worker_consumes_uuid_only_message(
    isolated_redis, monkeypatch, settings, retry_delivery
):
    from time import monotonic, sleep

    from apps.notifications.management.commands import dispatch_notifications
    from apps.notifications.tasks import QUEUE, TASK_NAME, register_delivery_task
    from celery import Celery
    from celery.contrib.testing.worker import start_worker
    from celery.signals import before_task_publish

    identifier = notice()
    observed = []
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True

    if retry_delivery:
        provider = ScriptedProvider([DeliveryOutcome.RETRYABLE_REJECTION, DeliveryOutcome.ACCEPTED])
        deliver = worker.process_delivery

        def process(identifier, *, check_guard):
            return deliver(identifier, check_guard=check_guard, resolve_provider=lambda _: provider)

        monkeypatch.setattr(worker, "process_delivery", process)

    def inspect_message(sender=None, body=None, **kwargs):
        if sender == TASK_NAME:
            observed.append(body[0])

    with isolated_redis("broker") as repository:
        connection = repository.client.connection_pool.connection_kwargs
        broker = f"redis+socket://serviceflow:{connection['password']}@{connection['path']}?virtual_host=14"
        settings.CELERY_BROKER_URL = broker
        celery = Celery("notifications-test", broker=broker)
        celery.conf.update(
            task_ignore_result=True, worker_prefetch_multiplier=1, task_acks_late=True
        )
        register_delivery_task(celery, Mock(return_value=GuardDecision.SEND))
        monkeypatch.setattr(dispatch_notifications, "app", celery)
        before_task_publish.connect(inspect_message, weak=False)
        try:
            with start_worker(celery, queues=[QUEUE], perform_ping_check=False):
                states = (State.QUEUED, State.ACCEPTED) if retry_delivery else (State.ACCEPTED,)
                for number, expected in enumerate(states, 1):
                    dispatch_notifications.Command().handle(once=True)
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        row = NotificationDelivery.objects.get(pk=identifier)
                        if row.state == expected and row.attempt_count == number:
                            break
                        sleep(0.025)
                    else:
                        pytest.fail("The isolated Celery worker did not finish delivery.")
                    if expected == State.QUEUED:
                        ready(identifier)
        finally:
            before_task_publish.disconnect(inspect_message)
            celery.close()
    assert observed == [[str(identifier)]] * (2 if retry_delivery else 1)


@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_expiry_reaps_payload_without_spending_attempt():
    identifier = notice()
    now = timezone.now()
    NotificationDelivery.objects.filter(pk=identifier).update(
        created_at=now - timedelta(minutes=2),
        expires_at=now - timedelta(minutes=1),
    )
    worker.reap_expired()
    row = NotificationDelivery.objects.get(pk=identifier)
    assert row.state == State.EXPIRED and row.ciphertext is None and row.attempt_count == 0


@pytest.mark.postgresql
@pytest.mark.usefixtures("notifications_commit_db", "notification_keys")
def test_broker_outage_retains_outbox_for_redispatch(monkeypatch, settings):
    from apps.notifications.management.commands import dispatch_notifications
    from kombu.exceptions import OperationalError

    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.CELERY_BROKER_URL = "redis://127.0.0.1:6399/0"
    identifier = notice()
    publisher = Mock(side_effect=[OperationalError("Synthetic broker outage."), None])
    monkeypatch.setattr(dispatch_notifications.app, "send_task", publisher)
    dispatch_notifications.Command().handle(once=True)
    row = NotificationDelivery.objects.get(pk=identifier)
    assert row.ciphertext and row.dispatch_until > timezone.now()
    assert row.attempt_count == 0
    dispatch_notifications.Command().handle(once=True)
    assert publisher.call_count == 1
    NotificationDelivery.objects.filter(pk=identifier).update(dispatch_until=timezone.now())
    dispatch_notifications.Command().handle(once=True)
    assert publisher.call_count == 2
    assert all(call.kwargs["args"] == [str(identifier)] for call in publisher.call_args_list)


@pytest.mark.redis
def test_registered_task_crosses_disposable_broker_without_database(
    isolated_redis,
    monkeypatch,
    settings,
):
    from queue import Queue
    from threading import Event
    from time import monotonic, sleep

    from apps.notifications.tasks import QUEUE, TASK_NAME, register_delivery_task
    from celery import Celery
    from celery.contrib.testing.worker import start_worker
    from redis import Redis

    delivered = Queue()
    guard = Mock()
    release = Event()
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True

    def process(identifier, **kwargs):
        delivered.put(identifier)
        release.wait(5)

    monkeypatch.setattr(worker, "process_delivery", process)
    identifier = uuid4()
    with isolated_redis("broker") as repository:
        connection = repository.client.connection_pool.connection_kwargs
        broker = f"redis+socket://serviceflow:{connection['password']}@{connection['path']}?virtual_host=14"
        with Celery("notification-broker-smoke", broker=broker) as celery:
            celery.conf.update(
                task_serializer="json",
                accept_content=["json"],
                task_ignore_result=True,
                task_acks_late=True,
                worker_prefetch_multiplier=1,
            )
            register_delivery_task(celery, guard)
            with start_worker(celery, queues=[QUEUE], perform_ping_check=False, shutdown_timeout=8):
                with Redis(
                    unix_socket_path=connection["path"],
                    username="serviceflow",
                    password=connection["password"],
                    db=14,
                ) as broker_state:
                    try:
                        celery.send_task(
                            TASK_NAME, args=[str(identifier)], queue=QUEUE, retry=False
                        )
                        assert delivered.get(timeout=5) == identifier
                        assert broker_state.hlen("unacked") == 1
                    finally:
                        release.set()
                    deadline = monotonic() + 5
                    while broker_state.hlen("unacked") and monotonic() < deadline:
                        sleep(0.025)
                    assert broker_state.hlen("unacked") == 0
    guard.assert_not_called()


@pytest.mark.postgresql
@pytest.mark.parametrize("authorized", [True, False])
def test_restored_historical_route_rechecks_guard_outside_provider_io(
    notifications_commit_db, notification_keys, settings, monkeypatch, authorized
):
    from tests.notifications.test_outbox import otp_request, synthetic_registry

    initial = settings.NOTIFICATION_PROVIDERS
    settings.NOTIFICATION_PROVIDERS, old = synthetic_registry(initial, "fixture-one")
    identifier = enqueue_notification(**otp_request())
    settings.NOTIFICATION_PROVIDERS, _ = synthetic_registry(initial, "fixture-two")
    guard = Mock(return_value=GuardDecision.SEND if authorized else GuardDecision.CANCEL)
    worker.process_delivery(identifier, check_guard=guard)
    row = NotificationDelivery.objects.get(pk=identifier)
    assert row.state == State.QUEUED and row.outcome_code == "provider_unavailable"
    assert row.provider_route == old.route and not row.attempts.exists()
    guard.assert_not_called()
    settings.NOTIFICATION_PROVIDERS, _ = synthetic_registry(initial, "fixture-two", keep=[old])
    credentials_seen = []

    def submit(self, message):
        assert not transaction.get_connection().in_atomic_block
        credentials_seen.append(message.approved_template.provider_template_id)
        return DeliveryOutcome.ACCEPTED

    monkeypatch.setattr("apps.notifications.adapters.fake.FakeSMSProvider.send", submit)
    NotificationDelivery.objects.filter(pk=identifier).update(next_attempt_at=timezone.now())
    worker.process_delivery(identifier, check_guard=guard)
    row.refresh_from_db()
    guard.assert_called_once()
    assert row.provider_route == old.route
    if authorized:
        assert row.state == State.ACCEPTED and credentials_seen == ["fixture-one"]
        assert row.attempts.get().provider_route == old.route
    else:
        assert row.state == State.CANCELLED and credentials_seen == []
        assert not row.attempts.exists()


@pytest.mark.postgresql
@pytest.mark.parametrize("expired", [False, True])
def test_legacy_envelope_requires_explicit_pin_and_preserves_attempt_route(
    notifications_commit_db, notification_keys, settings, monkeypatch, expired
):
    from dataclasses import replace

    from apps.notifications.crypto import encrypt_payload, transport_payload
    from apps.notifications.rendering import render_email

    now = timezone.now()
    row = NotificationDelivery(
        channel="email",
        template="security_notice",
        locale="en",
        provider_route="test-email",
        expires_at=now + timedelta(minutes=5),
        next_attempt_at=now,
    )
    message = render_email(
        delivery_id=row.id,
        destination="synthetic@example.invalid",
        template=row.template,
        locale=row.locale,
        app_name="ServiceFlow",
    )
    envelope = encrypt_payload(
        row,
        transport_payload(message),
        keys=settings.AUTH_DELIVERY_KEYS,
        key_id=settings.AUTH_DELIVERY_ACTIVE_KEY_ID,
    )
    row.envelope_version, row.key_id, row.nonce, row.ciphertext = (
        envelope.version,
        envelope.key_id,
        envelope.nonce,
        envelope.ciphertext,
    )
    row.save()
    worker.process_delivery(row.id, check_guard=None)
    row.refresh_from_db()
    assert row.outcome_code == "provider_unavailable" and not row.attempts.exists()
    assert bytes(row.ciphertext) == envelope.ciphertext
    registry = settings.NOTIFICATION_PROVIDERS
    settings.NOTIFICATION_PROVIDERS = replace(
        registry, legacy_pins={"test-email": registry.defaults["email"].route}
    )
    if expired:
        monkeypatch.setattr(worker.timezone, "now", lambda: row.expires_at)
    NotificationDelivery.objects.filter(pk=row.pk).update(next_attempt_at=now)
    worker.process_delivery(row.id, check_guard=None)
    row.refresh_from_db()
    assert row.provider_route == "test-email" and row.ciphertext is None
    if expired:
        assert row.state == State.EXPIRED and not row.attempts.exists()
    else:
        assert row.state == State.ACCEPTED and row.attempts.get().provider_route == "test-email"
