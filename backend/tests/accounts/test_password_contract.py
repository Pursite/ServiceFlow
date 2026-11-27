from uuid import uuid4

import pytest
from apps.accounts.api import serializers
from apps.accounts.api.permissions import FullSession
from django.conf import settings
from django.middleware.csrf import get_token
from django.test import Client, RequestFactory
from django.urls import reverse
from drf_spectacular.generators import SchemaGenerator

PASSWORD = "Example-Synthetic-Credential-483! "
OTHER = "Different-Synthetic-Credential-352!"
CONTACT = {"email": "synthetic@example.invalid"}
OTP = {"challenge_id": str(uuid4()), "flow_id": str(uuid4()), "code": "826591"}
FLOWS = (
    ("register-email", serializers.EmailRegistrationInput, CONTACT, "password"),
    (
        "verify-email-reclaim",
        serializers.EmailReclaimVerifyInput,
        {**CONTACT, **OTP},
        "new_password",
    ),
    ("password-set", serializers.PasswordSetInput, {"proof": "A" * 43}, "new_password"),
    (
        "password-change",
        serializers.PasswordChangeInput,
        {"current_password": OTHER},
        "new_password",
    ),
    (
        "complete-recovery",
        serializers.RecoveryCompleteInput,
        {"channel": "email", "flow_id": OTP["flow_id"], "proof": "A" * 43},
        "new_password",
    ),
)


@pytest.mark.parametrize(("route", "serializer", "fields", "chosen"), FLOWS)
def test_confirmation_is_exact_and_excluded_from_service_data(route, serializer, fields, chosen):
    form = serializer(data={**fields, chosen: PASSWORD, "confirm_password": PASSWORD})
    assert form.is_valid(), route
    assert form.validated_data[chosen] == PASSWORD
    assert "confirm_password" not in form.validated_data
    assert form.fields[chosen].write_only
    assert form.fields["confirm_password"].write_only


@pytest.mark.parametrize(("route", "serializer", "fields", "chosen"), FLOWS)
@pytest.mark.parametrize(
    ("confirmation", "error_code"),
    [
        ({}, "required"),
        ({"confirm_password": PASSWORD.strip()}, "password_mismatch"),
        ({"confirm_password": ""}, "blank"),
        ({"confirm_password": 123}, "invalid"),
        ({"confirm_password": None}, "null"),
    ],
)
def test_invalid_confirmation_is_rejected_at_http_boundary(
    route, serializer, fields, chosen, confirmation, error_code, monkeypatch, caplog
):
    # Reach the real serializer with valid CSRF independently of a database session.
    monkeypatch.setattr(FullSession, "has_permission", lambda *args: True)
    request = RequestFactory().get("/")
    token = get_token(request)
    client = Client(enforce_csrf_checks=True)
    client.cookies[settings.CSRF_COOKIE_NAME] = request.META["CSRF_COOKIE"]
    response = client.post(
        reverse(f"accounts_api:{route}"),
        {**fields, chosen: PASSWORD, **confirmation},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
        HTTP_ORIGIN="http://testserver",
    )

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["fields"]["confirm_password"][0]["code"] == error_code
    for secret in (PASSWORD.strip(), OTHER, OTP["code"]):
        assert secret not in response.content.decode()
        assert secret not in caplog.text


def test_openapi_requires_write_only_confirmation_only_on_password_creation_routes():
    schema = SchemaGenerator().get_schema(request=None, public=True)
    for route, _, _, chosen in FLOWS:
        path = reverse(f"accounts_api:{route}")
        ref = schema["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"][
            "$ref"
        ]
        model = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]
        assert {chosen, "confirm_password"} <= set(model["required"])
        assert model["properties"][chosen]["writeOnly"]
        assert model["properties"]["confirm_password"]["writeOnly"]
    for form in (
        serializers.EmailLoginInput,
        serializers.PasswordReauthInput,
        serializers.RecoveryVerifyInput,
        serializers.EmailChangeInput,
    ):
        assert "confirm_password" not in form().fields
