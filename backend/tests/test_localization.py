from concurrent.futures import ThreadPoolExecutor

import pytest
from apps.accounts.api.exceptions import handle_exception
from apps.accounts.security.repository import RateLimited
from apps.notifications.rendering import EmailTemplate, render_email
from config.urls import (
    handler400 as handler400,
)
from config.urls import (
    handler403 as handler403,
)
from config.urls import (
    handler404 as handler404,
)
from config.urls import (
    handler500 as handler500,
)
from config.urls import urlpatterns
from django.core.exceptions import SuspiciousOperation
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import path
from django.utils.translation import get_language, override
from rest_framework.exceptions import ValidationError


def broken_view(request):
    raise RuntimeError("Synthetic private diagnostic")


def oversized_view(request):
    raise SuspiciousOperation("Synthetic private diagnostic")


def simple_view(request):
    return HttpResponse(get_language())


urlpatterns = [
    *urlpatterns,
    path("broken/", broken_view),
    path("api/v1/broken/", broken_view),
    path("api/v1/oversized/", oversized_view),
    path("language-probe/", simple_view),
]


def test_html_language_selection_is_independent_of_browser_and_session(monkeypatch):
    monkeypatch.setattr("config.views.showcase_rows", lambda: [])
    client = Client(enforce_csrf_checks=True)
    result = client.get("/", follow=True, headers={"Accept-Language": "en"})
    assert result.headers["Content-Language"] == "fa"
    assert b'<html lang="fa" dir="rtl">' in result.content
    assert "Cookie" in result.headers["Vary"]
    token = client.cookies["csrftoken"].value
    rejected = client.post("/language/", {"language": "en"})
    assert rejected.status_code == 403
    assert rejected.headers["Content-Language"] == "fa"
    for target in ("//outside.invalid/", "/%2Foutside.invalid/", "/\\outside.invalid/"):
        result = client.post(
            "/language/",
            {"language": "en", "next": target},
            headers={"X-CSRFToken": token},
            secure=True,
            HTTP_REFERER="https://testserver/",
        )
        assert result.status_code == 303
        assert result.headers["Location"] == "/"
        cookie = result.cookies["serviceflow_language"]
        assert cookie.value == "en" and cookie["secure"]
        assert cookie["path"] == "/" and cookie["samesite"] == "Lax"
        assert not cookie["domain"] and not cookie["httponly"]
    result = client.get("/", follow=True)
    assert b'<html lang="en" dir="ltr">' in result.content
    assert Client().get("/").headers["Content-Language"] == "fa"
    client.cookies["serviceflow_language"] = "fr"
    assert client.get("/").headers["Content-Language"] == "fa"


@pytest.mark.parametrize(("language", "direction"), [("fa", "rtl"), ("en", "ltr")])
@override_settings(ROOT_URLCONF=__name__, DEBUG=False)
def test_failed_requests_keep_html_or_json_in_the_selected_language(language, direction):
    client = Client(raise_request_exception=False, enforce_csrf_checks=True)
    client.cookies["serviceflow_language"] = language
    for url, status in (("/missing/", 404), ("/broken/", 500)):
        response = client.get(url)
        assert response.status_code == status
        assert f'<html lang="{language}" dir="{direction}">'.encode() in response.content
        assert "Synthetic private diagnostic" not in response.content.decode()
        assert response.headers["Cache-Control"] == "no-store"
    for url, status, code in (
        ("/api/v1/missing/", 404, "not_found"),
        ("/api/v1/broken/", 500, "server_error"),
        ("/api/v1/oversized/", 400, "bad_request"),
    ):
        response = client.get(url, headers={"Accept-Language": language})
        assert response.status_code == status
        assert response.headers["Content-Language"] == language
        assert set(response.json()) == {"error"}
        assert response.json()["error"]["code"] == code
        assert "Synthetic private diagnostic" not in response.content.decode()
    response = client.get("/", headers={"Host": "unsafe.invalid"})
    assert response.status_code == 400
    assert response.headers["Content-Language"] == language
    response = client.post("/api/v1/account/auth/login/email/", {}, content_type="application/json")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


def test_api_header_negotiation_and_rate_limit_headers():
    client = Client(enforce_csrf_checks=True)
    target = "/api/v1/account/auth/login/email/"
    bare = client.post(target, {}, content_type="application/json")
    assert bare.headers["Content-Language"] == "en"
    client.cookies["serviceflow_language"] = "fa"
    preferred = client.post(target, {}, content_type="application/json")
    assert preferred.json()["error"]["message"] != bare.json()["error"]["message"]
    explicit = client.post(
        target, {}, content_type="application/json", headers={"Accept-Language": "en"}
    )
    assert explicit.json() == bare.json()
    assert "Cookie" in explicit.headers["Vary"] and "Accept-Language" in explicit.headers["Vary"]

    with override("fa"):
        result = handle_exception(RateLimited(37), {})
    assert result.status_code == 429
    assert result.headers["Retry-After"] == "37"
    assert result.data["error"]["code"] == "rate_limited"

    client.get("/missing-csrf-bootstrap-test/")
    invalid = client.post(
        target,
        {"email": "invalid"},
        content_type="application/json",
        headers={"X-CSRFToken": client.cookies["csrftoken"].value, "Accept-Language": "fa"},
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["fields"]["email"][0]["code"] == "invalid_email"
    assert invalid.json()["error"]["fields"]["password"][0]["code"] == "required"


def test_field_specific_messages_keep_codes_and_bounds():
    fields = {
        "duration_minutes": ["unsafe raw detail"],
        "buffer_after_minutes": ["other raw detail"],
    }
    with override("fa"):
        result = handle_exception(ValidationError(fields, code="max_value"), {})
    duration = result.data["error"]["fields"]["duration_minutes"][0]
    buffer = result.data["error"]["fields"]["buffer_after_minutes"][0]
    assert duration["code"] == buffer["code"] == "max_value"
    assert "720" in duration["message"] and "180" in buffer["message"]
    assert "raw detail" not in str(result.data)


def test_nested_validation_uses_the_established_field_envelope():
    error = ValidationError({"items": [{"phone": ["A rejected value"]}]}, code="invalid")
    with override("fa"):
        response = handle_exception(error, {})
    assert response.status_code == 400
    assert response.data["error"]["fields"]["items"][0]["code"] == "{'phone': ['invalid']}"
    assert "A rejected value" not in str(response.data)


@override_settings(ROOT_URLCONF=__name__)
def test_language_context_is_restored_between_and_within_threads():
    def get(locale):
        client = Client()
        client.cookies["serviceflow_language"] = locale
        with override("en"):
            actual = client.get("/language-probe/").content.decode()
            return actual, get_language()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(get, ("fa", "en", "fa", "en"))) == [
            ("fa", "en"),
            ("en", "en"),
            ("fa", "en"),
            ("en", "en"),
        ]


@pytest.mark.parametrize(("locale", "ambient"), [("fa", "en"), ("en", "fa")])
def test_notification_rendering_uses_explicit_locale(locale, ambient):
    from uuid import uuid4

    with override(ambient):
        result = render_email(
            delivery_id=uuid4(),
            destination="person@example.test",
            template=EmailTemplate.PASSWORD_RESET,
            locale=locale,
            app_name="ServiceFlow",
            code="012345",
            expiration_minutes=5,
        )
        assert get_language() == ambient
    assert result.locale == locale
    assert f'lang="{locale}"' in result.html
    assert "012345" in result.text and "012345" in result.html
