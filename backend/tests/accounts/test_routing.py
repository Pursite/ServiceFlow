import pytest
from apps.accounts.api.urls import urlpatterns
from django.urls import Resolver404, resolve, reverse


def test_all_accounts_routes_use_the_account_api_root():
    for route in urlpatterns:
        path = reverse(f"accounts_api:{route.name}")
        assert path.startswith("/api/v1/account/")
        assert "/api/v1/account/accounts/" not in path


@pytest.mark.parametrize(
    ("route_name", "expected_path"),
    (
        ("csrf", "/api/v1/account/auth/csrf/"),
        ("session", "/api/v1/account/auth/session/"),
        ("login-email", "/api/v1/account/auth/login/email/"),
        ("register-email", "/api/v1/account/auth/register/email/"),
        ("start-phone", "/api/v1/account/auth/phone/start/"),
        ("verify-phone", "/api/v1/account/auth/phone/verify/"),
        ("resend-phone", "/api/v1/account/auth/phone/resend/"),
        ("logout", "/api/v1/account/auth/logout/"),
        ("logout-all", "/api/v1/account/auth/logout/all/"),
        ("me", "/api/v1/account/me/"),
        ("password-set", "/api/v1/account/me/password/set/"),
        ("password-change", "/api/v1/account/me/password/change/"),
        ("start-phone-change", "/api/v1/account/me/phone/start/"),
        ("start-phone-reauth", "/api/v1/account/me/reauth/phone/start/"),
    ),
)
def test_public_account_route_contract(route_name, expected_path):
    assert reverse(f"accounts_api:{route_name}") == expected_path
    assert resolve(expected_path).view_name == f"accounts_api:{route_name}"


@pytest.mark.parametrize(
    "path",
    (
        "/api/v1/auth/csrf/",
        "/api/v1/accounts/me/",
        "/api/v1/account/accounts/me/",
        "/api/v1/account/auth/login/email/otp/",
    ),
)
def test_obsolete_account_paths_do_not_resolve(path):
    with pytest.raises(Resolver404):
        resolve(path)


def test_locations_api_prefix_and_names_remain_unchanged():
    assert reverse("locations_api:countries") == "/api/v1/locations/countries/"
    assert reverse("locations_api:regions") == "/api/v1/locations/regions/"
    assert reverse("locations_api:cities") == "/api/v1/locations/cities/"
    assert reverse("locations_api:me") == "/api/v1/locations/me/"
