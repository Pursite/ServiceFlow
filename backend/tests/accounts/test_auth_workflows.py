import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID

import pytest
from apps.accounts.models import OtpRedemptionReceipt, User
from apps.accounts.security import recovery
from apps.notifications.crypto import decrypt_message
from apps.notifications.models import NotificationDelivery
from django.contrib.sessions.models import Session
from django.db import connections
from django.test import Client

pytestmark = [pytest.mark.postgresql, pytest.mark.redis]
PASSWORD = "Candle-Forest-Harbor-197!"
NEW_PASSWORD = "Fresh-Maple-Canyon-203!"
PHONE = "+12025550123"
EMAIL = "serviceflow-auth-test@example.invalid"


@pytest.fixture
def workflow(disposable_security_sql, isolated_redis, monkeypatch, settings):
    models = (Session, User, NotificationDelivery)
    assert not any(model.objects.exists() for model in models), (
        "Expected a dedicated empty API target."
    )
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = True
    settings.RATE_LIMIT_HMAC_KEY = b"r" * 32
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"p" * 32
    settings.OTP_HMAC_KEYS = {"test": b"o" * 32}
    settings.OTP_HMAC_ACTIVE_KEY_ID = "test"
    settings.AUTH_DELIVERY_KEYS = {"test": b"a" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    with isolated_redis("security") as repository:
        monkeypatch.setattr(recovery, "redis_client", lambda _: repository.client)
        try:
            yield repository
        finally:
            for model in (Session, NotificationDelivery, User):
                model.objects.all().delete()


class Browser:
    def __init__(self):
        self.client = Client(enforce_csrf_checks=True)
        self.bootstrap()

    def bootstrap(self):
        response = self.client.get("/api/v1/account/auth/csrf/")
        assert response.status_code == 200
        self.token = response.json()["csrf_token"]

    def post(self, path, **data):
        return self.client.post(
            f"/api/v1/account/{path}/",
            data,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=self.token,
            HTTP_ORIGIN="http://testserver",
        )

    def get(self, path):
        return self.client.get(f"/api/v1/account/{path}/")

    def get_location_preference(self):
        return self.client.get("/api/v1/locations/me/")

    def code(self, response):
        assert response.status_code == 202, response.status_code
        metadata = response.json()
        delivery = NotificationDelivery.objects.get(guard_ref=UUID(metadata["challenge_id"]))
        from django.conf import settings

        message = decrypt_message(delivery, keys=settings.AUTH_DELIVERY_KEYS)
        body = message.text
        return {
            **{key: value for key, value in metadata.items() if key != "expires_in"},
            "code": re.search(r"(?<![0-9])[0-9]{6}(?![0-9])", body)[0],
        }


def test_anonymous_email_registration_is_session_bound_and_requires_commit(workflow):
    browser = Browser()
    before = browser.client.cookies["sessionid"].value
    start = browser.post(
        "auth/register/email", email=EMAIL, password=PASSWORD, confirm_password=PASSWORD
    )
    otp = browser.code(start)
    assert browser.get("auth/session").json()["state"] == "anonymous"
    assert browser.get("me").status_code == 403
    assert browser.get_location_preference().status_code == 403
    assert (
        Browser().post("auth/email/verify", email=EMAIL, **otp).json()["error"]["code"]
        == "invalid_otp"
    )
    assert browser.post("auth/login/email", email=EMAIL, password=PASSWORD).status_code == 400
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    assert browser.client.cookies["sessionid"].value != before
    assert browser.get("me").json()["has_verified_email"]
    assert browser.get_location_preference().json()["city"] is None
    assert OtpRedemptionReceipt.objects.count() == 1
    assert Browser().post("auth/email/verify", email=EMAIL, **otp).status_code == 400
    login_browser = Browser()
    assert login_browser.post("auth/login/email", email=EMAIL, password=PASSWORD).status_code == 200
    assert login_browser.get_location_preference().json()["city"] is None


def test_phone_signup_password_set_changes_and_phone_recovery(workflow):
    browser = Browser()
    otp = browser.code(browser.post("auth/phone/start", phone_number=PHONE))
    assert not User.objects.filter(phone_number=PHONE).exists()
    assert browser.post("auth/phone/verify", phone_number=PHONE, **otp).status_code == 200
    browser.bootstrap()
    assert not browser.get("me").json()["has_usable_password"]
    assert browser.get_location_preference().json()["city"] is None
    no_csrf = browser.client.patch(
        "/api/v1/account/me/",
        {"first_name": "Armin"},
        content_type="application/json",
    )
    assert no_csrf.status_code == 403
    profile = browser.client.patch(
        "/api/v1/account/me/",
        {"first_name": "Armin", "last_name": "Tester"},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=browser.token,
    )
    assert profile.json()["profile_complete"]
    assert browser.get_location_preference().json()["city"] is None
    no_password = browser.post(
        "me/password/change",
        current_password=PASSWORD,
        new_password=NEW_PASSWORD,
        confirm_password=NEW_PASSWORD,
    )
    assert no_password.status_code == 409
    assert no_password.json()["error"]["code"] == "password_state_conflict"
    challenge = browser.code(browser.post("me/reauth/phone/start", purpose="set_password"))
    assert (
        browser.post("me/reauth/phone/verify", purpose="change_email", **challenge).status_code
        == 400
    )
    proof = browser.post("me/reauth/phone/verify", purpose="set_password", **challenge).json()[
        "proof"
    ]
    for new_password, confirmation, expected in (
        (PASSWORD, NEW_PASSWORD, "validation_error"),
        ("short", "short", "weak_password"),
    ):
        failed = browser.post(
            "me/password/set",
            proof=proof,
            new_password=new_password,
            confirm_password=confirmation,
        )
        assert failed.status_code == 400
        assert failed.json()["error"]["code"] == expected
    assert (
        browser.post(
            "me/password/set",
            proof=proof,
            new_password=PASSWORD,
            confirm_password=PASSWORD,
        ).status_code
        == 204
    )
    browser.bootstrap()
    repeat_set = browser.post(
        "me/password/set",
        proof=proof,
        new_password=PASSWORD,
        confirm_password=PASSWORD,
    )
    assert repeat_set.status_code == 409
    reuse = browser.post(
        "me/password/change",
        current_password=PASSWORD,
        new_password=PASSWORD,
        confirm_password=PASSWORD,
    )
    assert reuse.status_code == 400
    assert reuse.json()["error"]["code"] == "password_reuse"
    assert (
        browser.post(
            "me/password/change",
            current_password="wrong",
            new_password=NEW_PASSWORD,
            confirm_password=NEW_PASSWORD,
        ).status_code
        == 400
    )
    assert (
        browser.post(
            "me/password/change",
            current_password=PASSWORD,
            new_password=NEW_PASSWORD,
            confirm_password=NEW_PASSWORD,
        ).status_code
        == 204
    )
    other = Browser()
    contact = {"channel": "sms", "phone_number": PHONE}
    reset = other.code(other.post("auth/password/recovery/start", **contact))
    mismatch = other.post(
        "auth/password/recovery/verify",
        new_password=PASSWORD,
        confirm_password=NEW_PASSWORD,
        **contact,
        **reset,
    )
    assert mismatch.json()["error"]["fields"]["confirm_password"][0]["code"] == "password_mismatch"
    assert (
        other.post(
            "auth/password/recovery/verify",
            new_password=PASSWORD,
            confirm_password=PASSWORD,
            **contact,
            **reset,
        ).status_code
        == 204
    )
    assert other.get("auth/session").json()["state"] == "anonymous"
    assert browser.get("me").status_code == 403
    assert browser.get_location_preference().status_code == 403


def test_verified_email_recovery_and_contact_replacement(workflow):
    browser = Browser()
    otp = browser.code(
        browser.post(
            "auth/register/email", email=EMAIL, password=PASSWORD, confirm_password=PASSWORD
        )
    )
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    browser.bootstrap()
    new_email = "replacement@example.invalid"
    proof = browser.post(
        "me/reauth/password", purpose="change_email", current_password=PASSWORD
    ).json()["proof"]
    new_contact_otp = browser.code(browser.post("me/email/start", email=new_email, proof=proof))
    assert browser.get("me").json()["email"] == EMAIL
    assert (
        browser.post("me/email/verify", email=new_email, **new_contact_otp).json()["email"]
        == new_email
    )
    other = Browser()
    contact = {"channel": "email", "email": new_email}
    reset = other.code(other.post("auth/password/recovery/start", **contact))
    assert (
        other.post(
            "auth/password/recovery/verify",
            new_password=NEW_PASSWORD,
            confirm_password=NEW_PASSWORD,
            **contact,
            **reset,
        ).status_code
        == 204
    )
    assert browser.get("me").status_code == 403


def test_existing_verified_phone_can_login_and_redeem_only_once(workflow):
    from django.utils import timezone

    user = User.objects.create_user(phone_number=PHONE, phone_verified_at=timezone.now())
    browser = Browser()
    previous_session = browser.client.cookies["sessionid"].value
    started = browser.post("auth/phone/start", phone_number=PHONE, locale="fa")
    otp = browser.code(started)

    assert set(started.json()) == {"flow_id", "challenge_id", "expires_in"}
    assert "code" not in started.json()
    response = browser.post("auth/phone/verify", phone_number=PHONE, **otp)

    assert response.status_code == 200
    assert response.json() == {"state": "authenticated", "profile_complete": False}
    assert browser.client.cookies["sessionid"].value != previous_session
    assert browser.get("auth/session").json() == {
        "state": "authenticated",
        "profile_complete": False,
    }
    assert browser.get("me").json()["phone_number"] == PHONE
    assert User.objects.count() == 1
    assert User.objects.get(pk=user.pk).has_verified_phone

    replay = Browser().post("auth/phone/verify", phone_number=PHONE, **otp)
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "invalid_otp"
    assert OtpRedemptionReceipt.objects.count() == 1


def test_phone_login_rejects_wrong_and_expired_challenges(workflow):
    from time import sleep

    from django.utils import timezone

    User.objects.create_user(phone_number=PHONE, phone_verified_at=timezone.now())
    browser = Browser()
    otp = browser.code(browser.post("auth/phone/start", phone_number=PHONE))
    wrong_code = "000000" if otp["code"] != "000000" else "000001"

    wrong = browser.post(
        "auth/phone/verify",
        phone_number=PHONE,
        flow_id=otp["flow_id"],
        challenge_id=otp["challenge_id"],
        code=wrong_code,
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "invalid_otp"
    assert browser.get("auth/session").json()["state"] == "anonymous"

    epoch = recovery.recover_if_needed(workflow)
    key = workflow._key(epoch, "challenge", UUID(otp["challenge_id"]).hex)
    assert workflow.client.pexpire(key, 1)
    sleep(0.02)
    expired = browser.post("auth/phone/verify", phone_number=PHONE, **otp)
    assert expired.status_code == 400
    assert expired.json()["error"]["code"] == "invalid_otp"
    assert browser.get("auth/session").json()["state"] == "anonymous"


def test_phone_resend_replaces_challenge_and_requires_latest_id(workflow, monkeypatch):
    from apps.accounts.services import authentication
    from django.utils import timezone

    user = User.objects.create_user(phone_number=PHONE, phone_verified_at=timezone.now())
    rate_limit = authentication.RateLimit

    def no_phone_cooldown_for_resend_test(scope, digest, limit, window_seconds, cooldown_seconds=0):
        if scope == "issue-phone_login":
            cooldown_seconds = 0
        return rate_limit(scope, digest, limit, window_seconds, cooldown_seconds)

    monkeypatch.setattr(authentication, "RateLimit", no_phone_cooldown_for_resend_test)
    browser = Browser()
    first = browser.code(browser.post("auth/phone/start", phone_number=PHONE))
    resent_response = browser.post(
        "auth/phone/resend",
        phone_number=PHONE,
        flow_id=first["flow_id"],
        challenge_id=first["challenge_id"],
    )
    latest = browser.code(resent_response)

    assert latest["challenge_id"] != first["challenge_id"]
    assert latest["code"] != first["code"]
    assert "code" not in resent_response.json()
    stale = browser.post("auth/phone/verify", phone_number=PHONE, **first)
    assert stale.status_code == 400
    assert stale.json()["error"]["code"] == "invalid_otp"
    verified = browser.post("auth/phone/verify", phone_number=PHONE, **latest)
    assert verified.status_code == 200
    assert User.objects.count() == 1
    assert User.objects.get(pk=user.pk).has_verified_phone


def test_reclaim_retires_provisional_account_without_transferring_its_password(workflow):
    original = Browser()
    first = original.post(
        "auth/register/email", email=EMAIL, password=PASSWORD, confirm_password=PASSWORD
    )
    assert first.status_code == 202
    old = User.objects.get(email=EMAIL)
    reclaimed = Browser()
    otp = reclaimed.code(reclaimed.post("auth/email/reclaim/start", email=EMAIL))
    assert (
        reclaimed.post(
            "auth/email/reclaim/verify",
            email=EMAIL,
            new_password=NEW_PASSWORD,
            confirm_password=NEW_PASSWORD,
            **otp,
        ).status_code
        == 200
    )
    old.refresh_from_db()
    assert (
        not old.is_active and old.retired_at and old.email is None and not old.has_usable_password()
    )
    assert User.objects.get(email=EMAIL).check_password(NEW_PASSWORD)


def test_concurrent_phone_redemption_commits_once(workflow):
    browser = Browser()
    otp = browser.code(browser.post("auth/phone/start", phone_number=PHONE))
    barrier = Barrier(2, timeout=5)

    def verify():
        worker = Browser.__new__(Browser)
        worker.client = Client(enforce_csrf_checks=True)
        worker.client.cookies.update(browser.client.cookies)
        worker.token = browser.token
        try:
            barrier.wait()
            return worker.post("auth/phone/verify", phone_number=PHONE, **otp).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(lambda _: verify(), range(2)))
    assert statuses == [200, 400]
    assert User.objects.filter(phone_number=PHONE).count() == 1
    assert OtpRedemptionReceipt.objects.count() == 1


def test_phone_attachment_and_replacement_cannot_reuse_reauthentication(workflow):
    browser = Browser()
    otp = browser.code(
        browser.post(
            "auth/register/email", email=EMAIL, password=PASSWORD, confirm_password=PASSWORD
        )
    )
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    browser.bootstrap()

    def password_proof():
        response = browser.post(
            "me/reauth/password", purpose="change_phone", current_password=PASSWORD
        )
        assert response.status_code == 200
        return response.json()["proof"]

    proof = password_proof()
    attachment = browser.code(browser.post("me/phone/start", phone_number=PHONE, proof=proof))
    assert browser.get("me").json()["phone_number"] is None
    assert browser.post("me/phone/verify", phone_number=PHONE, **attachment).status_code == 200
    browser.bootstrap()
    replacement = "+12025550124"
    stale = browser.post("me/phone/start", phone_number=replacement, proof=proof)
    assert stale.json()["error"]["code"] == "invalid_proof"
    # Use a different target outside the stale attempt's cooldown window.
    replacement = "+12025550125"
    changed = browser.code(
        browser.post("me/phone/start", phone_number=replacement, proof=password_proof())
    )
    assert browser.get("me").json()["phone_number"] == PHONE
    assert browser.post("me/phone/verify", phone_number=replacement, **changed).status_code == 200
    assert browser.get("me").json()["phone_number"] == replacement
    assert not User.objects.filter(phone_number=PHONE).exists()


def test_missing_security_dependency_denies_new_challenges(workflow, settings):
    browser = Browser()
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = False
    unavailable = browser.post("auth/phone/start", phone_number=PHONE)
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "security_unavailable"
    assert not NotificationDelivery.objects.exists()
    assert browser.post("auth/logout").status_code == 204


def test_global_logout_invalidates_other_sessions(workflow):
    browser = Browser()
    otp = browser.code(
        browser.post(
            "auth/register/email", email=EMAIL, password=PASSWORD, confirm_password=PASSWORD
        )
    )
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    browser.bootstrap()
    other = Browser()
    assert other.post("auth/login/email", email=EMAIL, password=PASSWORD).status_code == 200
    assert other.get("me").status_code == 200
    assert browser.post("auth/logout/all").status_code == 204
    assert browser.get("me").status_code == 403
    assert other.get("me").status_code == 403


def test_concurrent_anonymous_starts_preserve_distinct_flow_slots(workflow, monkeypatch):
    from apps.accounts.services import registration
    from apps.accounts.services.authentication import FLOWS

    recovery.recover_if_needed(workflow)
    browser = Browser()
    barrier = Barrier(2, timeout=5)
    persist = registration._persist_flow

    def synchronized_persist(*args):
        barrier.wait()
        return persist(*args)

    monkeypatch.setattr(registration, "_persist_flow", synchronized_persist)

    def start(call):
        path, kwargs = call
        worker = Browser.__new__(Browser)
        worker.client = Client(enforce_csrf_checks=True)
        worker.client.cookies.update(browser.client.cookies)
        worker.token = browser.token
        try:
            return worker.post(path, **kwargs).status_code
        finally:
            connections.close_all()

    calls = [
        ("auth/phone/start", {"phone_number": PHONE}),
        (
            "auth/register/email",
            {"email": EMAIL, "password": PASSWORD, "confirm_password": PASSWORD},
        ),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(start, calls)) == [202, 202]
    assert set(browser.client.session[FLOWS]) == {"phone_login", "confirm_email"}


def test_concurrent_password_changes_reject_one_stale_snapshot(workflow, monkeypatch):
    from apps.accounts.services import passwords

    browser = Browser()
    challenge = browser.code(
        browser.post(
            "auth/register/email",
            email=EMAIL,
            password=PASSWORD,
            confirm_password=PASSWORD,
        )
    )
    assert browser.post("auth/email/verify", email=EMAIL, **challenge).status_code == 200
    browser.bootstrap()
    before = User.objects.get(email=EMAIL).security_version
    barrier = Barrier(2, timeout=5)
    lock_actor = passwords.lock_actor

    def synchronize(snapshot):
        barrier.wait()
        return lock_actor(snapshot)

    monkeypatch.setattr(passwords, "lock_actor", synchronize)

    def change(candidate):
        worker = Browser.__new__(Browser)
        worker.client = Client(enforce_csrf_checks=True)
        worker.client.cookies.update(browser.client.cookies)
        worker.token = browser.token
        try:
            return worker.post(
                "me/password/change",
                current_password=PASSWORD,
                new_password=candidate,
                confirm_password=candidate,
            ).status_code
        finally:
            connections.close_all()

    candidates = (NEW_PASSWORD, "Another-Genuine-Test-Phrase-214!")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(change, candidates)) == [204, 409]
    updated = User.objects.get(email=EMAIL)
    assert updated.security_version == before + 1
    assert sum(updated.check_password(candidate) for candidate in candidates) == 1


def test_verified_email_account_cannot_recover_via_sms(workflow):
    from django.utils import timezone

    User.objects.create_user(
        email=EMAIL,
        password=PASSWORD,
        email_verified_at=timezone.now(),
        phone_number=PHONE,
        phone_verified_at=timezone.now(),
    )
    contact = {"channel": "sms", "phone_number": PHONE}
    browser = Browser()
    response = browser.post("auth/password/recovery/start", **contact)
    assert response.status_code == 202
    assert not NotificationDelivery.objects.exists()
    reset = {key: response.json()[key] for key in ("challenge_id", "flow_id")}
    reject = browser.post(
        "auth/password/recovery/verify",
        code="682154",
        new_password=NEW_PASSWORD,
        confirm_password=NEW_PASSWORD,
        **contact,
        **reset,
    )
    assert reject.json()["error"]["code"] == "invalid_otp"
    assert User.objects.get(email=EMAIL).check_password(PASSWORD)


def test_expired_and_consumed_password_setup_proofs_are_rejected(workflow):
    from datetime import timedelta

    from apps.accounts.models import ReauthenticationProof
    from django.utils import timezone

    browser = Browser()
    login = browser.code(browser.post("auth/phone/start", phone_number=PHONE))
    assert browser.post("auth/phone/verify", phone_number=PHONE, **login).status_code == 200
    browser.bootstrap()
    purpose = "set_password"
    challenge = browser.code(browser.post("me/reauth/phone/start", purpose=purpose))
    proof = browser.post("me/reauth/phone/verify", purpose=purpose, **challenge).json()["proof"]
    stored = ReauthenticationProof.objects.get(purpose=purpose)
    now = timezone.now()
    original = (stored.created_at, stored.expires_at)
    updates = (
        {"created_at": now - timedelta(minutes=10), "expires_at": now - timedelta(minutes=5)},
        {"created_at": original[0], "expires_at": original[1], "consumed_at": now},
    )
    for changes in updates:
        ReauthenticationProof.objects.filter(pk=stored.pk).update(**changes)
        response = browser.post(
            "me/password/set",
            proof=proof,
            new_password=PASSWORD,
            confirm_password=PASSWORD,
        )
        assert response.json()["error"]["code"] == "invalid_proof"
    assert not User.objects.get(phone_number=PHONE).has_usable_password()


def test_recovery_fails_closed_during_actual_redis_outage(workflow, monkeypatch, tmp_path):
    from redis import Redis

    browser = Browser()
    contact = {"channel": "email", "email": EMAIL}
    with Redis(unix_socket_path=str(tmp_path / "offline.sock"), decode_responses=True) as offline:
        monkeypatch.setattr(recovery, "redis_client", lambda _: offline)
        response = browser.post("auth/password/recovery/start", **contact)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "security_unavailable"
    assert not NotificationDelivery.objects.exists()
    assert browser.get("auth/session").json()["state"] == "anonymous"
