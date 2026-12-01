from datetime import timedelta

import pytest
from apps.accounts.models import User
from django.contrib.auth import authenticate
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]

PASSWORD = "Candle-Forest-Harbor-197!"


def test_email_authentication_requires_a_permanent_active_public_user():
    now = timezone.now()
    pending = User.objects.create_user(
        email="pending@example.com",
        password=PASSWORD,
        email_confirmation_expires_at=now + timedelta(hours=1),
    )
    assert authenticate(username=pending.username, password=PASSWORD) is None
    assert authenticate(email=pending.email, password=PASSWORD) is None
    pending.email_confirmation_expires_at = None
    pending.save()
    assert authenticate(email=" PENDING@example.com ", password=PASSWORD) == pending
    assert not pending.has_verified_email
    pending.email_verified_at = now
    pending.save(update_fields=["email_verified_at"])
    assert authenticate(email=pending.email, password=PASSWORD) == pending
    assert authenticate(email=pending.email, password="Incorrect-password-238") is None
    assert authenticate(username=pending.username, password=PASSWORD) is None
    pending.is_active = False
    pending.save(update_fields=["is_active"])
    assert authenticate(email=pending.email, password=PASSWORD) is None


def test_passwordless_retired_and_staff_boundaries():
    now = timezone.now()
    staff = User.objects.create_superuser(username="admin-test", password=PASSWORD)
    assert authenticate(username=staff.username, password=PASSWORD) == staff
    assert authenticate(email=staff.username, password=PASSWORD) is None
    assert (
        authenticate(username=staff.username, email="staff@example.com", password=PASSWORD) is None
    )
    staff.is_active = False
    staff.save(update_fields=["is_active"])
    assert authenticate(username=staff.username, password=PASSWORD) is None
    phone = User.objects.create_user(phone_number="+989120000123", phone_verified_at=now)
    assert not phone.has_usable_password()
    assert authenticate(username=phone.username, password=PASSWORD) is None
    phone.email = "passwordless@example.com"
    phone.email_verified_at = now
    phone.save()
    assert authenticate(email=phone.email, password=PASSWORD) is None
    phone.email = phone.email_verified_at = phone.phone_number = phone.phone_verified_at = None
    phone.retired_at = now
    phone.set_password(PASSWORD)
    phone.save()
    assert authenticate(username=phone.username, password=PASSWORD) is None
