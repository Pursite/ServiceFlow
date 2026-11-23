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
    with isolated_redis() as repository:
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
        response = self.client.get("/api/v1/auth/csrf/")
        assert response.status_code == 200
        self.token = response.json()["csrf_token"]

    def post(self, path, **data):
        return self.client.post(
            f"/api/v1/{path}/",
            data,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=self.token,
            HTTP_ORIGIN="http://testserver",
        )

    def get(self, path):
        return self.client.get(f"/api/v1/{path}/")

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
    start = browser.post("auth/register/email", email=EMAIL, password=PASSWORD)
    otp = browser.code(start)
    assert browser.get("auth/session").json()["state"] == "anonymous"
    assert browser.get("accounts/me").status_code == 403
    assert (
        Browser().post("auth/email/verify", email=EMAIL, **otp).json()["error"]["code"]
        == "invalid_otp"
    )
    assert browser.post("auth/login/email", email=EMAIL, password=PASSWORD).status_code == 400
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    assert browser.client.cookies["sessionid"].value != before
    assert browser.get("accounts/me").json()["has_verified_email"]
    assert OtpRedemptionReceipt.objects.count() == 1
    assert Browser().post("auth/email/verify", email=EMAIL, **otp).status_code == 400


def test_phone_signup_password_set_changes_and_phone_recovery(workflow):
    browser = Browser()
    otp = browser.code(browser.post("auth/phone/start", phone_number=PHONE))
    assert not User.objects.filter(phone_number=PHONE).exists()
    assert browser.post("auth/phone/verify", phone_number=PHONE, **otp).status_code == 200
    browser.bootstrap()
    assert not browser.get("accounts/me").json()["has_usable_password"]
    no_csrf = browser.client.patch(
        "/api/v1/accounts/me/",
        {"first_name": "Armin"},
        content_type="application/json",
    )
    assert no_csrf.status_code == 403
    profile = browser.client.patch(
        "/api/v1/accounts/me/",
        {"first_name": "Armin", "last_name": "Tester"},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=browser.token,
    )
    assert profile.json()["profile_complete"]
    challenge = browser.code(browser.post("accounts/me/reauth/phone/start", purpose="set_password"))
    assert (
        browser.post(
            "accounts/me/reauth/phone/verify", purpose="change_email", **challenge
        ).status_code
        == 400
    )
    proof = browser.post(
        "accounts/me/reauth/phone/verify", purpose="set_password", **challenge
    ).json()["proof"]
    assert (
        browser.post("accounts/me/password/set", proof=proof, new_password=PASSWORD).status_code
        == 204
    )
    browser.bootstrap()
    assert (
        browser.post(
            "accounts/me/password/change", current_password="wrong", new_password=NEW_PASSWORD
        ).status_code
        == 400
    )
    assert (
        browser.post(
            "accounts/me/password/change", current_password=PASSWORD, new_password=NEW_PASSWORD
        ).status_code
        == 204
    )
    other = Browser()
    contact = {"channel": "sms", "phone_number": PHONE}
    reset = other.code(other.post("auth/password/recovery/start", **contact))
    assert (
        other.post(
            "auth/password/recovery/verify", new_password=PASSWORD, **contact, **reset
        ).status_code
        == 204
    )
    assert other.get("auth/session").json()["state"] == "anonymous"
    assert browser.get("accounts/me").status_code == 403


def test_verified_email_recovery_and_contact_replacement(workflow):
    browser = Browser()
    otp = browser.code(browser.post("auth/register/email", email=EMAIL, password=PASSWORD))
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    browser.bootstrap()
    new_email = "replacement@example.invalid"
    proof = browser.post(
        "accounts/me/reauth/password", purpose="change_email", current_password=PASSWORD
    ).json()["proof"]
    new_contact_otp = browser.code(
        browser.post("accounts/me/email/start", email=new_email, proof=proof)
    )
    assert browser.get("accounts/me").json()["email"] == EMAIL
    assert (
        browser.post("accounts/me/email/verify", email=new_email, **new_contact_otp).json()["email"]
        == new_email
    )
    other = Browser()
    contact = {"channel": "email", "email": new_email}
    reset = other.code(other.post("auth/password/recovery/start", **contact))
    assert (
        other.post(
            "auth/password/recovery/verify", new_password=NEW_PASSWORD, **contact, **reset
        ).status_code
        == 204
    )
    assert browser.get("accounts/me").status_code == 403


def test_reclaim_retires_provisional_account_without_transferring_its_password(workflow):
    original = Browser()
    first = original.post("auth/register/email", email=EMAIL, password=PASSWORD)
    assert first.status_code == 202
    old = User.objects.get(email=EMAIL)
    reclaimed = Browser()
    otp = reclaimed.code(reclaimed.post("auth/email/reclaim/start", email=EMAIL))
    assert (
        reclaimed.post(
            "auth/email/reclaim/verify", email=EMAIL, new_password=NEW_PASSWORD, **otp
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
    otp = browser.code(browser.post("auth/register/email", email=EMAIL, password=PASSWORD))
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    browser.bootstrap()

    def password_proof():
        response = browser.post(
            "accounts/me/reauth/password", purpose="change_phone", current_password=PASSWORD
        )
        assert response.status_code == 200
        return response.json()["proof"]

    proof = password_proof()
    attachment = browser.code(
        browser.post("accounts/me/phone/start", phone_number=PHONE, proof=proof)
    )
    assert browser.get("accounts/me").json()["phone_number"] is None
    assert (
        browser.post("accounts/me/phone/verify", phone_number=PHONE, **attachment).status_code
        == 200
    )
    browser.bootstrap()
    replacement = "+12025550124"
    stale = browser.post("accounts/me/phone/start", phone_number=replacement, proof=proof)
    assert stale.json()["error"]["code"] == "invalid_proof"
    # Use a different target outside the stale attempt's cooldown window.
    replacement = "+12025550125"
    changed = browser.code(
        browser.post("accounts/me/phone/start", phone_number=replacement, proof=password_proof())
    )
    assert browser.get("accounts/me").json()["phone_number"] == PHONE
    assert (
        browser.post("accounts/me/phone/verify", phone_number=replacement, **changed).status_code
        == 200
    )
    assert browser.get("accounts/me").json()["phone_number"] == replacement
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
    otp = browser.code(browser.post("auth/register/email", email=EMAIL, password=PASSWORD))
    assert browser.post("auth/email/verify", email=EMAIL, **otp).status_code == 200
    browser.bootstrap()
    other = Browser()
    assert other.post("auth/login/email", email=EMAIL, password=PASSWORD).status_code == 200
    assert other.get("accounts/me").status_code == 200
    assert browser.post("auth/logout/all").status_code == 204
    assert browser.get("accounts/me").status_code == 403
    assert other.get("accounts/me").status_code == 403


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
        ("auth/register/email", {"email": EMAIL, "password": PASSWORD}),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(start, calls)) == [202, 202]
    assert set(browser.client.session[FLOWS]) == {"phone_login", "confirm_email"}
