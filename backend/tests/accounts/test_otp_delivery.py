from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from apps.accounts.security import delivery_guard
from apps.accounts.security.repository import (
    Epoch,
    Operation,
    OtpContext,
    ResendUnavailable,
    SecurityUnavailable,
    otp_digest,
)
from apps.accounts.services import otp_delivery
from apps.notifications.contracts import DeliveryGuardRequest, GuardDecision
from django.utils import timezone

pytestmark = pytest.mark.redis


@pytest.fixture
def otp_runtime(isolated_redis, settings, monkeypatch):
    settings.RATE_LIMIT_HMAC_KEY = b"r" * 32
    settings.OTP_HMAC_KEYS = {"otp": b"o" * 32}
    settings.OTP_HMAC_ACTIVE_KEY_ID = "otp"
    with isolated_redis("security") as repository:
        run_id, _ = repository.probe()
        epoch = Epoch(uuid4(), run_id)
        repository.begin_rebuild(epoch)
        repository.publish_rebuild(epoch)
        monkeypatch.setattr(otp_delivery, "security_repository", lambda: repository)
        monkeypatch.setattr(delivery_guard, "security_repository", lambda: repository)
        monkeypatch.setattr(delivery_guard, "recover_if_needed", lambda _: epoch)
        monkeypatch.setattr(otp_delivery, "fence_epoch", Mock())
        monkeypatch.setattr(delivery_guard, "fence_epoch", Mock())
        monkeypatch.setattr(delivery_guard, "_matches_identity", Mock(return_value=True))
        monkeypatch.setattr(
            otp_delivery,
            "transaction",
            SimpleNamespace(
                get_connection=lambda: SimpleNamespace(in_atomic_block=True), on_commit=Mock()
            ),
        )
        monkeypatch.setattr(delivery_guard, "transaction", SimpleNamespace(atomic=nullcontext))
        monkeypatch.setattr(otp_delivery, "enqueue_notification", Mock())
        yield repository, epoch


def context():
    recipient = "+989120000123"
    return OtpContext(
        "phone_login",
        delivery_guard.destination_digest("sms", recipient),
        "a" * 64,
        phone_revision=0,
    )


def guard_request(queued):
    return DeliveryGuardRequest(
        delivery_id=queued.delivery_id,
        guard_ref=queued.challenge_id,
        channel="sms",
        expires_at=queued.expires_at,
        recipient="+989120000123",
    )


def issued_permit(repository, epoch, bound):
    permit = repository.reserve(epoch, Operation.ISSUE, bound.scope, ())
    repository.confirm(permit)
    return permit


def test_pending_proof_activates_only_for_matching_committed_delivery(otp_runtime, settings):
    repository, epoch = otp_runtime
    bound = context()
    queued = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound),
        context=bound,
        recipient="+98 912 000 0123",
        locale="fa",
    )
    sent = otp_delivery.enqueue_notification.call_args.kwargs
    assert sent["delivery_id"] == queued.delivery_id
    assert sent["guard_ref"] == queued.challenge_id
    assert sent["recipient"] == "+989120000123" and sent["locale"] == "fa"
    assert sent["context"].code not in repr(queued)
    otp_delivery.transaction.on_commit.assert_called_once()
    verify = repository.reserve(epoch, Operation.VERIFY, bound.scope, ())
    repository.confirm(verify)
    candidate = otp_digest(
        settings.OTP_HMAC_KEYS["otp"], queued.challenge_id, bound, sent["context"].code
    )
    assert not repository.verify_and_consume(verify, queued.challenge_id, bound, candidate)

    request = guard_request(queued)
    assert (
        delivery_guard.check_delivery_guard(replace(request, delivery_id=uuid4()))
        == GuardDecision.CANCEL
    )
    assert (
        delivery_guard.check_delivery_guard(replace(request, recipient="+989120000124"))
        == GuardDecision.CANCEL
    )
    assert delivery_guard.check_delivery_guard(request) == GuardDecision.SEND
    verify = repository.reserve(epoch, Operation.VERIFY, bound.scope, ())
    repository.confirm(verify)
    assert repository.verify_and_consume(verify, queued.challenge_id, bound, candidate)
    assert delivery_guard.check_delivery_guard(request) == GuardDecision.CANCEL


def test_resend_supersedes_pending_delivery_only_after_activation(otp_runtime):
    repository, epoch = otp_runtime
    bound = context()
    notice = {"context": bound, "recipient": "+989120000123", "locale": "en"}
    first = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound),
        **notice,
    )
    assert delivery_guard.check_delivery_guard(guard_request(first)) == GuardDecision.SEND
    second = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound),
        resend_of=first.challenge_id,
        **notice,
    )
    assert delivery_guard.check_delivery_guard(guard_request(first)) == GuardDecision.SEND
    assert delivery_guard.check_delivery_guard(guard_request(second)) == GuardDecision.SEND
    assert delivery_guard.check_delivery_guard(guard_request(first)) == GuardDecision.CANCEL
    with pytest.raises(ResendUnavailable):
        otp_delivery.enqueue_authorized_otp(
            permit=issued_permit(repository, epoch, bound),
            resend_of=first.challenge_id,
            **notice,
        )


def test_security_outage_and_missing_otp_key_defer(otp_runtime, settings, monkeypatch):
    repository, epoch = otp_runtime
    bound = context()
    queued = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound),
        context=bound,
        recipient="+989120000123",
        locale="en",
    )
    request = guard_request(queued)
    settings.OTP_HMAC_KEYS = {}
    assert delivery_guard.check_delivery_guard(request) == GuardDecision.DEFER
    monkeypatch.setattr(
        delivery_guard, "security_repository", Mock(side_effect=SecurityUnavailable)
    )
    assert delivery_guard.check_delivery_guard(request) == GuardDecision.DEFER


def test_guard_rejects_expiry_without_resolving_repository(monkeypatch):
    resolve = Mock()
    monkeypatch.setattr(delivery_guard, "security_repository", resolve)
    request = DeliveryGuardRequest(
        uuid4(),
        uuid4(),
        "sms",
        datetime.now(UTC) + timedelta(seconds=5),
        "+989120000123",
    )
    assert delivery_guard.check_delivery_guard(request) == GuardDecision.CANCEL
    resolve.assert_not_called()


@pytest.mark.postgresql
def test_sql_rollback_leaves_no_sendable_otp(
    disposable_security_sql,
    isolated_redis,
    settings,
    monkeypatch,
):
    from apps.accounts.security.recovery import admit, recover_if_needed
    from apps.notifications.models import NotificationDelivery
    from django.db import transaction

    settings.RATE_LIMIT_HMAC_KEY = b"r" * 32
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"p" * 32
    settings.AUTH_DELIVERY_KEYS = {"enc": b"e" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "enc"
    settings.OTP_HMAC_KEYS = {"otp": b"o" * 32}
    settings.OTP_HMAC_ACTIVE_KEY_ID = "otp"
    with isolated_redis("security") as repository:
        monkeypatch.setattr(otp_delivery, "security_repository", lambda: repository)
        bound = context()
        permit = admit(repository, Operation.ISSUE, bound.scope, ())
        with pytest.raises(RuntimeError, match="rollback"):
            with transaction.atomic():
                queued = otp_delivery.enqueue_authorized_otp(
                    permit=permit,
                    context=bound,
                    recipient="+989120000123",
                    locale="en",
                )
                assert queued.expires_at > timezone.now()
                raise RuntimeError("rollback")
        assert not NotificationDelivery.objects.filter(pk=queued.delivery_id).exists()
        epoch = recover_if_needed(repository)
        verify = admit(repository, Operation.VERIFY, bound.scope, ())
        assert not repository.verify_and_consume(verify, queued.challenge_id, bound, "a" * 64)
        assert repository.challenge_context(epoch, queued.challenge_id) is not None


def test_consuming_predecessor_cancels_a_prepared_resend(otp_runtime, settings):
    repository, epoch = otp_runtime
    bound = context()
    notice = {"context": bound, "recipient": "+989120000123", "locale": "en"}
    first = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound), **notice
    )
    first_code = otp_delivery.enqueue_notification.call_args.kwargs["context"].code
    assert delivery_guard.check_delivery_guard(guard_request(first)) == GuardDecision.SEND
    second = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound), resend_of=first.challenge_id, **notice
    )
    permit = repository.reserve(epoch, Operation.VERIFY, bound.scope, ())
    repository.confirm(permit)
    candidate = otp_digest(settings.OTP_HMAC_KEYS["otp"], first.challenge_id, bound, first_code)
    assert repository.verify_and_consume(permit, first.challenge_id, bound, candidate)
    assert delivery_guard.check_delivery_guard(guard_request(second)) == GuardDecision.CANCEL


def test_exhausting_predecessor_cancels_a_prepared_resend(otp_runtime):
    repository, epoch = otp_runtime
    bound = context()
    notice = {"context": bound, "recipient": "+989120000123", "locale": "en"}
    first = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound), **notice
    )
    assert delivery_guard.check_delivery_guard(guard_request(first)) == GuardDecision.SEND
    successor = otp_delivery.enqueue_authorized_otp(
        permit=issued_permit(repository, epoch, bound), resend_of=first.challenge_id, **notice
    )
    for _ in range(5):
        permit = repository.reserve(epoch, Operation.VERIFY, bound.scope, ())
        repository.confirm(permit)
        assert not repository.verify_and_consume(permit, first.challenge_id, bound, "a" * 64)
    assert delivery_guard.check_delivery_guard(guard_request(successor)) == GuardDecision.CANCEL
