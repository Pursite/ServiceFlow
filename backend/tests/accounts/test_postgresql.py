from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from apps.accounts.models import (
    AuthenticationDelivery,
    ChallengePurpose,
    ChallengeState,
    Channel,
    DeliveryKind,
    DeliveryState,
    OTPChallenge,
    ProofPurpose,
    RateLimitBucket,
    ReauthenticationProof,
    SecurityAuditEvent,
    User,
)
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


def assert_constraint(name, write):
    with pytest.raises(IntegrityError) as violation, transaction.atomic():
        write()
    assert violation.value.__cause__.diag.constraint_name == name


@pytest.fixture
def pending_user():
    return User.objects.create_user(
        email="Database+signup@EXAMPLE.ORG",
        password="test-only A Strong, Random Passphrase!",
        email_confirmation_expires_at=timezone.now() + timedelta(hours=24),
    )


@pytest.fixture
def phone_challenge():
    now = timezone.now()
    return OTPChallenge.objects.create(
        purpose=ChallengePurpose.PHONE_LOGIN,
        channel=Channel.SMS,
        destination_digest="a" * 64,
        session_digest="b" * 64,
        code_digest="c" * 64,
        code_key_id="test",
        destination_ciphertext=b"synthetic payload",
        destination_nonce=b"x" * 12,
        destination_key_id="test",
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )


def test_pending_account_persists_normalized_address_and_password(pending_user):
    pending_user.refresh_from_db()
    assert pending_user.email == "database+signup@example.org"
    assert not pending_user.has_verified_email
    assert pending_user.check_password("test-only A Strong, Random Passphrase!")
    assert pending_user.username.startswith("sf-")
    assert not pending_user.is_profile_complete


def test_phone_only_account_persists_with_unusable_password():
    user = User.objects.create_user(
        phone_number="+98 912 000 0123", phone_verified_at=timezone.now()
    )
    user.refresh_from_db()
    assert user.phone_number == "+989120000123"
    assert user.has_verified_phone
    assert user.email is None
    assert not user.has_usable_password()


def test_email_uniqueness_and_case_are_enforced(pending_user):
    def insert(email):
        User.objects.create(username=uuid4().hex, email=email, email_verified_at=timezone.now())

    assert_constraint("accounts_user_email_ci_uniq", lambda: insert(pending_user.email))
    assert_constraint("accounts_user_email_state_ck", lambda: insert(pending_user.email.upper()))


def test_database_rejects_inconsistent_email_and_phone_trust():
    assert_constraint(
        "accounts_user_email_state_ck",
        lambda: User.objects.create(
            username="state-email",
            email="no-proof@example.org",
            email_confirmation_expires_at=timezone.now(),
            email_verified_at=timezone.now(),
        ),
    )
    assert_constraint(
        "accounts_user_phone_state_ck",
        lambda: User.objects.create(username="state-phone", phone_number="+989120000123"),
    )


def test_verified_phone_cannot_belong_to_two_users():
    def insert():
        User.objects.create_user(phone_number="+989120000123", phone_verified_at=timezone.now())

    insert()
    assert_constraint("accounts_user_phone_uniq", insert)


def test_persisted_security_version_invalidates_session_auth_hash(pending_user):
    prior_hash = pending_user.get_session_auth_hash()
    User.objects.filter(pk=pending_user.pk).update(security_version=2)
    pending_user.refresh_from_db()
    assert pending_user.get_session_auth_hash() != prior_hash


def test_open_challenge_scope_cannot_be_duplicated(phone_challenge):
    phone_challenge.pk = uuid4()
    assert_constraint(
        "accounts_otp_open_scope_uniq", lambda: phone_challenge.save(force_insert=True)
    )


def test_open_challenge_rejects_plaintext_code_and_exhausted_attempts(phone_challenge):
    challenge = OTPChallenge.objects.filter(pk=phone_challenge.pk)
    assert_constraint(
        "accounts_otp_digest_format_ck", lambda: challenge.update(code_digest="012345")
    )
    assert_constraint("accounts_otp_attempts_ck", lambda: challenge.update(attempts=5))


def test_closing_challenge_requires_scrubbing_encrypted_destination(phone_challenge):
    challenge = OTPChallenge.objects.filter(pk=phone_challenge.pk)
    assert_constraint(
        "accounts_otp_lifecycle_ck",
        lambda: challenge.update(state=ChallengeState.CONSUMED, closed_at=timezone.now()),
    )
    assert (
        challenge.update(
            state=ChallengeState.CONSUMED,
            closed_at=timezone.now(),
            destination_ciphertext=None,
            destination_nonce=None,
            destination_key_id=None,
        )
        == 1
    )


def test_outbox_requires_payload_and_scrubs_terminal_rows(phone_challenge):
    fields = {
        "challenge": phone_challenge,
        "kind": DeliveryKind.OTP,
        "channel": Channel.SMS,
        "template": "phone_login",
        "expires_at": phone_challenge.expires_at,
    }
    assert_constraint(
        "accounts_delivery_lifecycle_ck", lambda: AuthenticationDelivery.objects.create(**fields)
    )
    delivery = AuthenticationDelivery.objects.create(
        **fields,
        payload_ciphertext=b"synthetic payload",
        payload_nonce=b"x" * 12,
        payload_key_id="test",
    )
    outbox_row = AuthenticationDelivery.objects.filter(pk=delivery.pk)
    assert_constraint(
        "accounts_delivery_lifecycle_ck",
        lambda: outbox_row.update(
            state=DeliveryState.UNKNOWN, finished_at=timezone.now(), outcome_code="uncertain"
        ),
    )
    assert (
        outbox_row.update(
            state=DeliveryState.UNKNOWN,
            finished_at=timezone.now(),
            outcome_code="uncertain",
            payload_ciphertext=None,
            payload_nonce=None,
            payload_key_id=None,
        )
        == 1
    )


def test_rate_bucket_and_proof_require_valid_windows(pending_user):
    now = timezone.now()
    bucket = {"scope": "test", "key_digest": "a" * 64, "window_start": now}
    assert_constraint(
        "accounts_rate_window_ck", lambda: RateLimitBucket.objects.create(**bucket, expires_at=now)
    )
    RateLimitBucket.objects.create(**bucket, expires_at=now + timedelta(minutes=1))
    assert_constraint(
        "accounts_rate_bucket_uniq",
        lambda: RateLimitBucket.objects.create(**bucket, expires_at=now + timedelta(minutes=1)),
    )
    proof = ReauthenticationProof.objects.create(
        user=pending_user,
        digest="b" * 64,
        session_digest="c" * 64,
        security_version=pending_user.security_version,
        purpose=ProofPurpose.CHANGE_EMAIL,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    assert_constraint(
        "accounts_proof_bounds_ck",
        lambda: ReauthenticationProof.objects.filter(pk=proof.pk).update(
            consumed_at=proof.expires_at
        ),
    )


def test_user_deletion_cascades_proof_and_retains_audit(pending_user):
    now = timezone.now()
    proof = ReauthenticationProof.objects.create(
        user=pending_user,
        digest="a" * 64,
        session_digest="b" * 64,
        security_version=pending_user.security_version,
        purpose=ProofPurpose.CHANGE_PHONE,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    audit = SecurityAuditEvent.objects.create(user=pending_user, event="test_event", outcome="ok")
    pending_user.delete()
    assert not ReauthenticationProof.objects.filter(pk=proof.pk).exists()
    audit.refresh_from_db()
    assert audit.user_id is None


def test_postgresql_serializes_concurrent_verified_phone_claims():
    target = settings.DATABASES["default"]
    conninfo = {
        "dbname": target["NAME"],
        "user": target["USER"],
        "password": target["PASSWORD"],
        "host": target["HOST"],
        "port": target["PORT"],
        "connect_timeout": 5,
    }
    phone_number = "+989120000124"
    sql = """
        INSERT INTO accounts_user (
            username, password, first_name, last_name, is_superuser, is_staff,
            is_active, date_joined, phone_number, phone_verified_at, security_version
        ) VALUES (%s, %s, '', '', false, false, true, now(), %s, now(), 1)
    """

    def claim_phone(conn, handle):
        conn.execute(sql, (handle, "!", phone_number))

    with (
        psycopg.connect(**conninfo) as first,
        psycopg.connect(**conninfo) as second,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        handle = uuid4().hex
        claim_phone(first, handle)
        second.execute("SET LOCAL lock_timeout = '8s'")
        contender = pool.submit(claim_phone, second, uuid4().hex)
        try:
            deadline = monotonic() + 5
            while monotonic() < deadline:
                blocking_ids = first.execute(
                    "SELECT pg_blocking_pids(%s)", (second.info.backend_pid,)
                ).fetchone()[0]
                if first.info.backend_pid in blocking_ids:
                    break
                sleep(0.02)
            else:
                pytest.fail("The second claimant did not wait for the first unique-key write.")
        finally:
            first.rollback()
        contender.result(timeout=8)
        assert second.execute(
            "SELECT count(*) FROM accounts_user WHERE phone_number = %s", (phone_number,)
        ).fetchone() == (1,)
        second.rollback()
