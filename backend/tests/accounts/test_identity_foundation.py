from datetime import timedelta

import pytest
from apps.accounts.identity import normalize_email_address, normalize_phone_number
from apps.accounts.models import User
from django.core.exceptions import ValidationError
from django.utils import timezone


def test_email_normalizes_case_and_idna_without_dropping_plus_tag():
    assert normalize_email_address(" Ada+test@bücher.de ") == "ada+test@xn--bcher-kva.de"


@pytest.mark.parametrize(
    "email", ["missing-at.example", "äda@example.org", "ada@example.org\nBcc:a@b"]
)
def test_email_rejects_unsupported_forms(email):
    with pytest.raises(ValidationError):
        normalize_email_address(email)


def test_international_number_normalizes_to_e164():
    assert normalize_phone_number("+1 202 555 0123") == "+12025550123"


@pytest.mark.parametrize("phone", ["2025550123", "+12025550123 ext. 4", "+9991234"])
def test_phone_rejects_unsupported_forms(phone):
    with pytest.raises(ValidationError):
        normalize_phone_number(phone)


def test_profile_flags_do_not_use_administrative_status():
    user = User(
        first_name="Ada",
        last_name="Lovelace",
        phone_number="+989120000123",
        phone_verified_at=timezone.now(),
        is_active=False,
    )
    assert user.has_verified_phone
    assert user.is_profile_complete
    user.first_name = " "
    assert not user.is_profile_complete


def test_passwordless_public_account_builder():
    user = User.objects._build_public_user(
        phone_number="۰۹۱۲ ۰۰۰ ۰۱۲۳", phone_verified_at=timezone.now()
    )
    assert user.username.startswith("sf-")
    assert user.email is None
    assert user.phone_number == "+989120000123"
    assert not user.has_usable_password()


def test_manager_requires_password_for_pending_email():
    with pytest.raises(ValueError, match="requires a password"):
        User.objects._build_public_user(
            email="pending@example.org",
            email_confirmation_expires_at=timezone.now() + timedelta(hours=24),
        )


def test_superuser_requires_a_password():
    with pytest.raises(ValidationError, match="username and password"):
        User.objects._build_superuser("staff")


def test_hash_includes_the_account_security_version():
    user = User(password="synthetic-encoded-value", security_version=1)
    before = user._get_session_auth_hash(secret="synthetic-fallback")
    user.security_version += 1
    assert user._get_session_auth_hash(secret="synthetic-fallback") != before


def test_iranian_market_phone_input_and_capabilities():
    from apps.common.contacts import iran_business_contact, iran_mobile

    for raw in ("09120000123", "۰۹۱۲ (۰۰۰) ۰۱۲۳", "٠٠٩٨٩١٢٠٠٠٠١٢٣", "+98 912-000-0123"):
        assert iran_mobile(raw) == "+989120000123"
    assert iran_business_contact("۰۲۱ ۲۲۲۲ ۰۰۰۰") == "+982122220000"
    for unsupported in (
        "+982122220000",
        "+12025550123",
        "009120000123",
        "+9809120000123",
        "09120000123 x5",
    ):
        with pytest.raises(ValidationError):
            iran_mobile(unsupported)
