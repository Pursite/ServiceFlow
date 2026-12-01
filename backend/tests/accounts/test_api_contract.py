from unittest.mock import Mock
from uuid import uuid4

import pytest
from apps.accounts.api import serializers
from apps.accounts.auth_backends import BACKEND, AccountsBackend
from apps.accounts.models import (
    ChallengePurpose,
    OTPChallenge,
    OtpRedemptionReceipt,
    RecoveryPurpose,
    User,
)
from apps.accounts.security.repository import OtpContext, otp_digest
from apps.accounts.services import authentication
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.middleware.csrf import get_token
from django.test import Client, RequestFactory
from django.urls import resolve, reverse
from django.utils import timezone


@pytest.mark.parametrize(
    "name",
    (
        "login-email",
        "register-email",
        "verify-email",
        "resend-email",
        "verify-email-reclaim",
        "start-phone",
        "verify-phone",
        "resend-phone",
        "start-recovery",
        "verify-recovery",
        "resend-recovery",
        "logout",
        "logout-all",
        "password-set",
        "password-change",
        "start-phone-change",
        "change-email",
        "start-email-ownership",
        "resend-email-ownership",
        "verify-email-ownership",
        "complete-recovery",
        "reauth-password",
    ),
)
def test_unsafe_routes_enforce_anonymous_csrf(name):
    client = Client(enforce_csrf_checks=True)
    response = client.post(reverse(f"accounts_api:{name}"), {}, content_type="application/json")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert response.headers["Cache-Control"] == "no-store"


def test_protected_profile_requires_session():
    response = Client().get(reverse("accounts_api:me"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "authentication_required"


@pytest.fixture
def csrf_client():
    request = RequestFactory().get("/")
    token = get_token(request)
    client = Client(enforce_csrf_checks=True)
    client.cookies[settings.CSRF_COOKIE_NAME] = request.META["CSRF_COOKIE"]
    return client, token


def test_same_origin_csrf_reaches_the_login_service(csrf_client, monkeypatch):
    client, token = csrf_client
    calls = []

    def login(request, email, password):
        calls.append(email)
        assert password == "example-password"
        return type(
            "User",
            (),
            {
                "is_profile_complete": False,
                "is_authenticated": True,
                "is_active": True,
                "is_staff": False,
                "is_superuser": False,
                "retired_at": None,
                "has_verified_email": True,
            },
        )()

    monkeypatch.setattr(authentication, "authorize_action", lambda *args: None)
    monkeypatch.setattr(authentication, "authenticate", login)
    monkeypatch.setattr(authentication, "establish_session", lambda *args, **kwargs: None)
    for origin, credential, expected in (
        ("https://foreign.example", token, 403),
        ("http://testserver", "x" * 64, 403),
        ("http://testserver", token, 200),
    ):
        response = client.post(
            reverse("accounts_api:login-email"),
            {"email": "A@example.com", "password": "example-password"},
            content_type="application/json",
            HTTP_ORIGIN=origin,
            HTTP_X_CSRFTOKEN=credential,
        )
        assert response.status_code == expected
    assert calls == ["a@example.com"]


@pytest.mark.parametrize(
    ("body", "media_type", "status", "code"),
    (
        (
            '{"email": "a@example.com", "email": "b@example.com"}',
            "application/json",
            400,
            "parse_error",
        ),
        ("[]", "application/json", 400, "parse_error"),
        ("{" + " " * 16384 + "}", "application/json", 413, "request_too_large"),
        ("x", "text/plain", 415, "unsupported_media_type"),
        (
            '{"email": "a@example.com", "password": "x", "is_staff": true}',
            "application/json",
            400,
            "validation_error",
        ),
    ),
)
def test_parser_and_serializer_reject_unsafe_payload_shapes(
    csrf_client, body, media_type, status, code
):
    client, token = csrf_client
    response = client.post(
        reverse("accounts_api:login-email"),
        body,
        content_type=media_type,
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_otp_codes_are_strings_and_recovery_requires_exactly_one_contact():
    assert not serializers.VerifyInput(data={"challenge_id": uuid4(), "code": 123456}).is_valid()
    assert serializers.VerifyInput(data={"challenge_id": uuid4(), "code": "012345"}).is_valid()
    assert not serializers.RecoveryStartInput(
        data={"channel": "email", "email": "a@example.com", "phone_number": "+989120000123"}
    ).is_valid()
    assert not serializers.ProfileUpdateInput(data={"security_version": 5}).is_valid()


def test_phone_otp_request_contracts_and_receipts_do_not_expose_codes():
    challenge_id, flow_id = uuid4(), uuid4()
    start = serializers.PhoneStartInput(data={"phone_number": "۰۹۱۲ (۰۰۰) ۰۱۲۳", "locale": "fa"})
    assert start.is_valid(), start.errors
    assert start.validated_data == {"phone_number": "+989120000123", "locale": "fa"}

    verify = serializers.PhoneFlowVerifyInput(
        data={
            "phone_number": "+989120000123",
            "flow_id": str(flow_id),
            "challenge_id": str(challenge_id),
            "code": "012345",
        }
    )
    assert verify.is_valid(), verify.errors
    assert verify.validated_data["code"] == "012345"
    assert not serializers.PhoneFlowVerifyInput(
        data={
            "phone_number": "+989120000123",
            "flow_id": str(flow_id),
            "challenge_id": str(challenge_id),
            "code": 12345,
        }
    ).is_valid()

    resend = serializers.PhoneFlowResendInput(
        data={
            "phone_number": "+989120000123",
            "flow_id": str(flow_id),
            "challenge_id": str(challenge_id),
        }
    )
    assert resend.is_valid(), resend.errors
    receipt = serializers.FlowResponse(
        data={
            "flow_id": str(flow_id),
            "challenge_id": str(challenge_id),
            "expires_in": 300,
            "code": "012345",
        }
    )
    assert receipt.is_valid(), receipt.errors
    assert set(receipt.data) == {"flow_id", "challenge_id", "expires_in"}


def test_recovery_purposes_expand_receipts_only_and_are_bound_in_the_digest():
    legacy = dict(OTPChallenge._meta.get_field("purpose").choices)
    receipt = dict(OtpRedemptionReceipt._meta.get_field("purpose").choices)
    assert legacy.keys() == set(ChallengePurpose.values)
    assert receipt.keys() - legacy.keys() == {*RecoveryPurpose.values, "verify_email_owner"}
    key = b"test key"
    challenge = uuid4()
    common = ("1" * 64, "2" * 64)
    contexts = [
        OtpContext(RecoveryPurpose.EMAIL, *common),
        OtpContext(RecoveryPurpose.PHONE, *common),
        OtpContext("verify_email_owner", *common),
        OtpContext(ChallengePurpose.REAUTH_PHONE, *common, proof_purpose="change_phone"),
        OtpContext(ChallengePurpose.REAUTH_PHONE, *common, proof_purpose="set_password"),
    ]
    assert len({otp_digest(key, challenge, context, "012345") for context in contexts}) == 5


def test_forward_migration_preserves_the_historical_otp_schema():
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None)
    before = loader.project_state(
        [("accounts", "0002_phoneownershiprevision_securityadmission_and_more")]
    )
    after = loader.project_state([("accounts", "0003_extend_receipt_recovery_purposes")])
    assert before.models["accounts", "otpchallenge"] == after.models["accounts", "otpchallenge"]
    old_receipt = before.apps.get_model("accounts", "OtpRedemptionReceipt")
    new_receipt = after.apps.get_model("accounts", "OtpRedemptionReceipt")
    old_choices = dict(old_receipt._meta.get_field("purpose").choices)
    new_choices = dict(new_receipt._meta.get_field("purpose").choices)
    assert new_choices == {**old_choices, **dict(RecoveryPurpose.choices)}
    updated = loader.project_state([("accounts", "0004_password_first_authentication")])
    assert after.models["accounts", "otpchallenge"] == updated.models["accounts", "otpchallenge"]
    receipt = updated.apps.get_model("accounts", "OtpRedemptionReceipt")
    assert "verify_email_owner" in dict(receipt._meta.get_field("purpose").choices)


def test_default_backend_is_the_serviceflow_backend():
    from apps.accounts.auth_backends import BACKEND
    from django.contrib.auth import get_backends

    assert settings.AUTHENTICATION_BACKENDS == [BACKEND]
    assert len(get_backends()) == 1
    assert get_backends()[0].authenticate(None, password="Example-password-01") is None


def test_full_session_rejects_missing_and_restricted_assurance():
    from types import SimpleNamespace

    from apps.accounts.api.permissions import full_session

    user = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_staff=False,
        is_superuser=False,
        retired_at=None,
        has_verified_email=True,
        has_verified_phone=False,
    )
    request = SimpleNamespace(user=user, session={})
    assert not full_session(request)
    request.session[authentication.ASSURANCE] = "restricted"
    assert not full_session(request)
    request.session[authentication.ASSURANCE] = "full"
    assert full_session(request)
    request.user.is_active = False
    assert not full_session(request)


@pytest.mark.parametrize(
    ("identity", "assurance", "public_state", "registration_status"),
    (
        ("anonymous", None, "anonymous", 201),
        ("public", "full", "authenticated", 403),
        ("public", None, "anonymous", 403),
        ("public", "restricted", "anonymous", 403),
        ("staff", None, "anonymous", 403),
    ),
    ids=("anonymous", "full", "missing-assurance", "restricted-assurance", "staff"),
)
def test_signup_browser_session_boundary(
    identity, assurance, public_state, registration_status, settings, monkeypatch
):
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.cache"
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    client = Client(enforce_csrf_checks=True)
    if identity != "anonymous":
        user = User(
            pk=1,
            email="fixture@example.invalid",
            email_verified_at=timezone.now(),
            is_staff=identity == "staff",
        )
        monkeypatch.setattr(AccountsBackend, "get_user", lambda _backend, _pk: user)
        session = client.session
        session[SESSION_KEY] = str(user.pk)
        session[BACKEND_SESSION_KEY] = BACKEND
        session[HASH_SESSION_KEY] = user.get_session_auth_hash()
        if assurance is not None:
            session[authentication.ASSURANCE] = assurance
        session.save()

    session_url = reverse("accounts_api:session")
    csrf_url = reverse("accounts_api:csrf")
    register_url = reverse("accounts_api:register-email")
    session = {"state": "authenticated", "profile_complete": False}
    register = Mock(return_value=User())
    monkeypatch.setitem(resolve(register_url).func.view_initkwargs, "handler", register)
    response = client.get(session_url)
    assert response.status_code == 200
    assert response.json() == {
        "state": public_state,
        "profile_complete": False if public_state == "authenticated" else None,
    }
    csrf = client.get(csrf_url)
    assert csrf.status_code == 200
    headers = {"HTTP_ORIGIN": "http://testserver", "HTTP_X_CSRFTOKEN": csrf.json()["csrf_token"]}
    payload = {
        "email": "signup@example.invalid",
        "password": "Example signup phrase",
        "confirm_password": "Example signup phrase",
    }

    unverified = client.post(register_url, payload, content_type="application/json")
    assert unverified.status_code == 403
    assert unverified.json()["error"]["code"] == "csrf_failed"
    response = client.post(register_url, payload, content_type="application/json", **headers)
    assert response.status_code == registration_status
    if identity == "anonymous":
        assert response.json() == session
        register.assert_called_once()
        return

    assert response.json() == {
        "error": {
            "code": "forbidden",
            "message": "This operation is unavailable in the current session.",
        }
    }
    register.assert_not_called()
    if public_state == "anonymous":
        logout = client.post(
            reverse("accounts_api:logout"), {}, content_type="application/json", **headers
        )
        assert logout.status_code == 204
        stale = client.post(register_url, payload, content_type="application/json", **headers)
        assert stale.status_code == 403
        assert stale.json()["error"]["code"] == "csrf_failed"
        headers["HTTP_X_CSRFTOKEN"] = client.get(csrf_url).json()["csrf_token"]
        assert client.get(session_url).json() == {"state": "anonymous", "profile_complete": None}
        response = client.post(register_url, payload, content_type="application/json", **headers)
        assert response.status_code == 201
        assert response.json() == session
        register.assert_called_once()
