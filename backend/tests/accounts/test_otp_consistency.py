from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from apps.accounts.security import recovery, redemption
from apps.accounts.security.repository import (
    Epoch,
    Operation,
    OtpContext,
    Permit,
    SecurityUnavailable,
)
from django.db import OperationalError


@pytest.fixture
def authorization():
    epoch = Epoch(uuid4(), "a" * 40)
    context = OtpContext("confirm_email", "a" * 64, "b" * 64, user_id=17, security_version=1)
    issued_at = int(datetime.now(UTC).timestamp() * 1000)
    permit = Permit(
        uuid4(), epoch, Operation.VERIFY, context.scope, issued_at, ("global:" + "0" * 64,)
    )
    repository = Mock()
    repository.probe.return_value = (epoch.run_id, epoch.marker)
    return repository, permit, context


def test_ambiguous_redis_consume_never_starts_sql(authorization, monkeypatch):
    repository, permit, context = authorization
    repository.verify_and_consume.side_effect = SecurityUnavailable()
    receipt = Mock()
    monkeypatch.setattr(redemption, "connection", SimpleNamespace(in_atomic_block=False))
    monkeypatch.setattr(redemption, "OtpRedemptionReceipt", receipt)
    operation = Mock()

    with pytest.raises(SecurityUnavailable):
        redemption.redeem(repository, permit, uuid4(), context, "f" * 64, operation)

    repository.verify_and_consume.assert_called_once()
    receipt.objects.create.assert_not_called()
    operation.assert_not_called()


def test_lost_commit_ack_does_not_return_a_result_or_retry(authorization, monkeypatch):
    repository, permit, context = authorization
    repository.verify_and_consume.return_value = True

    @contextmanager
    def atomic(*, durable=False):
        yield
        if durable:
            raise OperationalError("Synthetic lost commit acknowledgement.")

    monkeypatch.setattr(redemption, "connection", SimpleNamespace(in_atomic_block=False))
    monkeypatch.setattr(redemption.transaction, "atomic", atomic)
    monkeypatch.setattr(redemption, "fence_epoch", Mock())
    receipt = Mock()
    monkeypatch.setattr(redemption, "OtpRedemptionReceipt", receipt)
    operation = Mock(return_value=(17, object()))

    with pytest.raises(SecurityUnavailable):
        redemption.redeem(repository, permit, uuid4(), context, "f" * 64, operation)

    repository.verify_and_consume.assert_called_once()
    receipt.objects.create.assert_called_once()
    operation.assert_called_once()


def test_redis_restart_after_consumption_prevents_an_effect(authorization, monkeypatch):
    repository, permit, context = authorization
    repository.verify_and_consume.return_value = True
    repository.probe.return_value = ("e" * 40, None)
    monkeypatch.setattr(redemption, "connection", SimpleNamespace(in_atomic_block=False))
    monkeypatch.setattr(redemption.transaction, "atomic", lambda **kwargs: nullcontext())
    monkeypatch.setattr(redemption, "fence_epoch", Mock())
    operation = Mock()

    with pytest.raises(SecurityUnavailable):
        redemption.redeem(repository, permit, uuid4(), context, "f" * 64, operation)

    operation.assert_not_called()


def test_failed_journal_commit_does_not_confirm_permit(authorization, monkeypatch):
    repository, permit, context = authorization
    repository.reserve.return_value = permit

    @contextmanager
    def atomic(*, durable=False):
        assert durable
        yield
        raise OperationalError("Synthetic journal commit failure.")

    monkeypatch.setattr(recovery, "recover_if_needed", lambda _: permit.epoch)
    monkeypatch.setattr(recovery.transaction, "atomic", atomic)
    monkeypatch.setattr(recovery, "fence_epoch", Mock())
    journal = Mock()
    monkeypatch.setattr(recovery, "SecurityAdmission", journal)

    with pytest.raises(SecurityUnavailable):
        recovery.admit(repository, Operation.VERIFY, context.scope, ())

    journal.objects.create.assert_called_once()
    repository.confirm.assert_not_called()


@pytest.fixture
def disposable_security_sql(django_db_setup, django_db_blocker, settings):
    """Real recovery commits across transactions. Keep this away from a shared test DB."""
    if settings.DATABASES["default"]["NAME"] != "serviceflow_test_security":
        pytest.skip("Provision and migrate the dedicated serviceflow_test_security database.")
    from apps.accounts.models import (
        OtpRedemptionReceipt,
        PhoneOwnershipRevision,
        SecurityAdmission,
        SecurityRuntimeState,
    )
    from django.db import connection

    with django_db_blocker.unblock():
        models = (
            OtpRedemptionReceipt,
            PhoneOwnershipRevision,
            SecurityAdmission,
            SecurityRuntimeState,
        )
        tables = set(connection.introspection.table_names())
        assert all(model._meta.db_table in tables for model in models), "Apply the reviewed schema."
        assert not any(model.objects.exists() for model in models), (
            "Expected an empty Security schema."
        )
        try:
            yield
        finally:
            for model in models:
                model.objects.all().delete()


@pytest.mark.postgresql
@pytest.mark.redis
def test_real_recovery_replays_sql_admissions(isolated_redis, disposable_security_sql):
    from apps.accounts.models import SecurityAdmission
    from apps.accounts.security.repository import RateLimit, RateLimited

    binding = "c" * 64
    rule = RateLimit("destination", "d" * 64, 1, 3600, cooldown_seconds=60)
    with isolated_redis() as repository:
        permit = recovery.admit(repository, Operation.PASSWORD, binding, [rule])
        repository.take_password_permit(permit)
        assert SecurityAdmission.objects.filter(pk=permit.id).exists()

    with isolated_redis() as repository:
        epoch = recovery.recover_if_needed(repository)
        assert epoch.id != permit.epoch.id
        with pytest.raises(RateLimited):
            recovery.admit(repository, Operation.PASSWORD, binding, [rule])
        assert SecurityAdmission.objects.count() == 1


@pytest.mark.postgresql
@pytest.mark.redis
def test_real_sql_failure_rolls_back_receipt_but_spends_code(
    isolated_redis, disposable_security_sql
):
    from apps.accounts.models import OtpRedemptionReceipt
    from apps.accounts.security.repository import otp_digest, otp_fingerprint

    context = OtpContext("confirm_email", "a" * 64, "b" * 64, user_id=17, security_version=1)
    challenge_id, delivery_id = uuid4(), uuid4()
    key = b"synthetic integration key"
    digest = otp_digest(key, challenge_id, context, "012345")

    def fail_operation(context, phone_locks):
        raise OperationalError("Synthetic failure after the SQL receipt insert.")

    with isolated_redis() as repository:
        issue = recovery.admit(repository, Operation.ISSUE, context.scope, ())
        assert repository.prepare(
            issue,
            challenge_id,
            delivery_id,
            context,
            digest=digest,
            fingerprint=otp_fingerprint(key, context, "012345"),
            key_id="test",
            ttl_seconds=300,
        )
        assert repository.activate_committed(issue.epoch, challenge_id, delivery_id, context)
        verify = recovery.admit(repository, Operation.VERIFY, context.scope, ())
        with pytest.raises(SecurityUnavailable):
            redemption.redeem(repository, verify, challenge_id, context, digest, fail_operation)
        assert not OtpRedemptionReceipt.objects.filter(pk=challenge_id).exists()

        retry = recovery.admit(repository, Operation.VERIFY, context.scope, ())
        with pytest.raises(redemption.InvalidOtp):
            redemption.redeem(repository, retry, challenge_id, context, digest, pytest.fail)
