from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import monotonic, sleep
from uuid import uuid4

import pytest
from apps.accounts.security.repository import (
    Epoch,
    Operation,
    OtpContext,
    RateLimit,
    RateLimited,
    SecurityUnavailable,
    generate_otp,
    otp_digest,
    otp_fingerprint,
)

pytestmark = pytest.mark.redis
KEY = b"synthetic verification key only"
FINGERPRINT_KEY = b"synthetic fingerprint key only"
CODE = "012345"


def boot(repository, rows=()):
    run_id, _ = repository.probe()
    epoch = Epoch(uuid4(), run_id)
    repository.begin_rebuild(epoch)
    repository.replay_admissions(epoch, rows)
    repository.publish_rebuild(epoch)
    return epoch


@pytest.fixture
def runtime(isolated_redis):
    with isolated_redis("security") as repository:
        yield repository, boot(repository)


@pytest.fixture
def context():
    return OtpContext("phone_login", "a" * 64, "b" * 64, phone_revision=0)


def allow(repository, epoch, operation, binding, limits=()):
    """Only for Redis script tests. The production confirmation follows the journal commit."""
    permit = repository.reserve(epoch, operation, binding, limits)
    repository.confirm(permit)
    return permit


def prepare(repository, permit, context, code=CODE, ttl=300):
    identifier, delivery = uuid4(), uuid4()
    expiry = repository.prepare(
        permit,
        identifier,
        delivery,
        context,
        digest=otp_digest(KEY, identifier, context, code),
        fingerprint=otp_fingerprint(FINGERPRINT_KEY, context, code),
        key_id="test-v1",
        ttl_seconds=ttl,
    )
    return identifier, delivery, expiry


def try_code(repository, epoch, identifier, context, code=CODE):
    permit = allow(repository, epoch, Operation.VERIFY, context.scope)
    return repository.verify_and_consume(
        permit, identifier, context, otp_digest(KEY, identifier, context, code)
    )


def test_pending_proof_cannot_verify_and_activation_requires_matching_delivery(runtime, context):
    repository, epoch = runtime
    permit = repository.reserve(epoch, Operation.ISSUE, context.scope, ())
    with pytest.raises(SecurityUnavailable):
        prepare(repository, permit, context)
    repository.confirm(permit)
    identifier, delivery, expiry = prepare(repository, permit, context)
    assert expiry
    stored = repository.client.get(repository._key(epoch, "challenge", identifier.hex))
    assert f'"{CODE}"' not in stored
    assert repository.challenge_context(epoch, identifier) == (context, "test-v1")
    assert not try_code(repository, epoch, identifier, context)
    assert not repository.activate_committed(epoch, identifier, uuid4(), context)
    assert repository.activate_committed(epoch, identifier, delivery, context, minimum_seconds=30)
    assert try_code(repository, epoch, identifier, context)
    assert not try_code(repository, epoch, identifier, context)
    assert not repository.activate_committed(epoch, identifier, delivery, context)


def test_fifth_bad_code_closes_proof_and_foreign_session_is_rejected(runtime, context):
    repository, epoch = runtime
    permit = allow(repository, epoch, Operation.ISSUE, context.scope)
    identifier, delivery, _ = prepare(repository, permit, context)
    assert repository.activate_committed(epoch, identifier, delivery, context)
    for _ in range(6):
        assert not try_code(
            repository, epoch, identifier, replace(context, session_digest="e" * 64)
        )
    for _ in range(5):
        assert not try_code(repository, epoch, identifier, context, "543210")
    assert not try_code(repository, epoch, identifier, context)


def test_concurrent_consume_has_only_one_winner(runtime, context):
    repository, epoch = runtime
    permit = allow(repository, epoch, Operation.ISSUE, context.scope)
    identifier, delivery, _ = prepare(repository, permit, context)
    assert repository.activate_committed(epoch, identifier, delivery, context)
    # Preparing all admissions first makes Redis verification the contested operation.
    permits = [allow(repository, epoch, Operation.VERIFY, context.scope) for _ in range(12)]
    candidate = otp_digest(KEY, identifier, context, CODE)
    with ThreadPoolExecutor(max_workers=8) as workers:
        results = workers.map(
            lambda issued: repository.verify_and_consume(issued, identifier, context, candidate),
            permits,
        )
        assert sum(results) == 1


def test_pending_resend_preserves_old_code_and_supersedes_only_on_activation(runtime, context):
    repository, epoch = runtime
    first, delivery, _ = prepare(
        repository, allow(repository, epoch, Operation.ISSUE, context.scope), context
    )
    assert repository.activate_committed(epoch, first, delivery, context)
    permit = allow(repository, epoch, Operation.ISSUE, context.scope)
    assert prepare(repository, permit, context)[2] is None
    second, replacement, _ = prepare(repository, permit, context, "987654")
    assert repository.activate_committed(epoch, first, delivery, context)
    assert repository.activate_committed(epoch, second, replacement, context)
    assert not try_code(repository, epoch, first, context)
    assert try_code(repository, epoch, second, context, "987654")


def test_wrong_security_version_cannot_consume_and_revoked_proof_cannot_send(runtime, context):
    repository, epoch = runtime
    context = replace(context, user_id=53, security_version=1)
    identifier, delivery, _ = prepare(
        repository, allow(repository, epoch, Operation.ISSUE, context.scope), context
    )
    changed_version = replace(context, security_version=2)
    assert not repository.activate_committed(epoch, identifier, delivery, changed_version)
    assert repository.activate_committed(epoch, identifier, delivery, context)
    assert not try_code(repository, epoch, identifier, changed_version)
    repository.revoke(epoch, identifier, context)
    assert not repository.activate_committed(epoch, identifier, delivery, context)
    assert not try_code(repository, epoch, identifier, context)


def test_rate_dimensions_and_password_permit_replay(runtime, context):
    repository, epoch = runtime
    shared = RateLimit("destination", "d" * 64, 1, 3600)
    permit = allow(repository, epoch, Operation.PASSWORD, context.scope, [shared])
    repository.take_password_permit(permit)
    with pytest.raises(SecurityUnavailable):
        repository.take_password_permit(permit)
    with pytest.raises(RateLimited, match="rate limited") as error:
        repository.reserve(epoch, Operation.PASSWORD, "e" * 64, [shared])
    assert 0 < error.value.retry_after <= 3600


def test_redis_restart_restores_rate_windows_without_old_challenge(isolated_redis, context):
    limit = RateLimit("destination", "d" * 64, 1, 3600, cooldown_seconds=60)
    with isolated_redis("security") as repository:
        epoch = boot(repository)
        permit = allow(repository, epoch, Operation.ISSUE, context.scope, [limit])
        identifier, delivery, _ = prepare(repository, permit, context)
        assert repository.activate_committed(epoch, identifier, delivery, context)
        row = (permit.id.hex, permit.admitted_ms, permit.dimensions)

    with isolated_redis("security") as repository:
        assert repository.probe()[1] is None
        with pytest.raises(SecurityUnavailable):
            repository.reserve(epoch, Operation.ISSUE, context.scope, [limit])
        new_epoch = boot(repository, [row, row])
        assert new_epoch != epoch
        assert not repository.activate_committed(new_epoch, identifier, delivery, context)
        with pytest.raises(RateLimited):
            repository.reserve(new_epoch, Operation.ISSUE, context.scope, [limit])
        rate_key = repository._key(new_epoch, "rate", limit.dimension)
        assert repository.client.zcard(rate_key) == 1


def test_expired_challenge_never_activates(runtime, context):
    repository, epoch = runtime
    permit = allow(repository, epoch, Operation.ISSUE, context.scope)
    identifier, delivery, _ = prepare(repository, permit, context, ttl=1)
    assert not repository.activate_committed(
        epoch, identifier, delivery, context, minimum_seconds=30
    )
    deadline = monotonic() + 3
    while repository.challenge_context(epoch, identifier) is not None and monotonic() < deadline:
        sleep(0.025)
    assert repository.challenge_context(epoch, identifier) is None
    assert not repository.activate_committed(epoch, identifier, delivery, context)


def test_generator_and_hmac_never_use_plaintext_for_storage(monkeypatch, context):
    monkeypatch.setattr("secrets.randbelow", lambda limit: 42)
    assert generate_otp() == "000042"
    first, second = uuid4(), uuid4()
    assert otp_digest(KEY, first, context, CODE) != otp_digest(KEY, second, context, CODE)
    with pytest.raises(ValueError, match="ASCII"):
        otp_digest(KEY, first, context, "۱۲۳۴۵۶")


def test_interrupted_recovery_cannot_publish_ready_marker(runtime, context):
    repository, epoch = runtime
    pending = Epoch(uuid4(), epoch.run_id)
    repository.begin_rebuild(pending)
    repository.client.delete(repository.rebuild_key)

    with pytest.raises(SecurityUnavailable):
        repository.publish_rebuild(pending)
    with pytest.raises(SecurityUnavailable):
        repository.reserve(pending, Operation.PASSWORD, context.scope, ())

    recovered = boot(repository)
    assert repository.reserve(recovered, Operation.PASSWORD, context.scope, ())


def test_security_acl_restart_and_outage_do_not_interrupt_broker(isolated_redis, context):
    from redis import Redis
    from redis.exceptions import AuthenticationError, NoPermissionError

    with isolated_redis("broker") as broker:
        broker_run_id = broker.probe()[0]
        broker.client.set("broker-probe", "ready")
        with isolated_redis("security") as security:
            epoch = boot(security)
            permit = allow(security, epoch, Operation.ISSUE, context.scope)
            identifier, delivery, _ = prepare(security, permit, context)
            assert security.activate_committed(epoch, identifier, delivery, context)
            assert epoch.run_id != broker_run_id
            with pytest.raises(NoPermissionError):
                security.client.get("broker-probe")
            with Redis(
                unix_socket_path=security.client.connection_pool.connection_kwargs["path"]
            ) as anonymous:
                with pytest.raises(AuthenticationError):
                    anonymous.ping()
            broker_socket = broker.client.connection_pool.connection_kwargs
            security_socket = security.client.connection_pool.connection_kwargs
            assert broker_socket["path"] != security_socket["path"]
            with Redis(
                unix_socket_path=broker_socket["path"],
                username="serviceflow",
                password=security_socket["password"],
            ) as wrong_instance:
                with pytest.raises(AuthenticationError):
                    wrong_instance.ping()
            for client in (broker.client, security.client):
                with pytest.raises(NoPermissionError):
                    client.flushdb()
        with pytest.raises(SecurityUnavailable):
            security.probe()

        assert broker.probe()[0] == broker_run_id
        assert broker.client.get("broker-probe") == "ready"
        with isolated_redis("security") as restarted:
            replacement = boot(restarted)
            assert replacement.run_id != epoch.run_id
            assert not try_code(restarted, replacement, identifier, context)
            fresh, fresh_delivery, _ = prepare(
                restarted, allow(restarted, replacement, Operation.ISSUE, context.scope), context
            )
            assert restarted.activate_committed(replacement, fresh, fresh_delivery, context)
            assert try_code(restarted, replacement, fresh, context)
            assert not try_code(restarted, replacement, fresh, context)
