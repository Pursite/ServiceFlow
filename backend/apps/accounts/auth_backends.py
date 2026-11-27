from asgiref.sync import sync_to_async
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.hashers import check_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from .identity import normalize_email_address
from .models import User

BACKEND = "apps.accounts.auth_backends.AccountsBackend"


class AccountsBackend(ModelBackend):
    """Public password login uses permanent email. Username is reserved for staff."""

    def user_can_authenticate(self, user):
        return super().user_can_authenticate(user) and user.retired_at is None

    @sensitive_variables()
    def authenticate(self, request, username=None, password=None, *, email=None, **kwargs):
        if (
            not isinstance(password, str)
            or len(password) > 128
            or (username is not None and email is not None)
        ):
            return None
        if email is None:
            if not isinstance(username, str):
                return None
            staff = User.objects.filter(
                username=User.normalize_username(username), is_staff=True
            ).first()
            if (
                not staff
                or not self.user_can_authenticate(staff)
                or not staff.has_usable_password()
            ):
                User().set_password(password)
                return None
            return staff if check_password(password, staff.password) else None
        try:
            email = normalize_email_address(email)
        except ValidationError:
            return None
        user = User.objects.filter(
            email=email,
            email_confirmation_expires_at__isnull=True,
            is_staff=False,
            is_superuser=False,
            is_active=True,
            retired_at__isnull=True,
        ).first()
        if user is None or not user.has_usable_password():
            User().set_password(password)
            return None
        version = user.security_version
        # Verify the snapshot without saving a hash upgrade over a concurrent password change.
        if not check_password(password, user.password):
            return None
        with transaction.atomic():
            current = User.objects.select_for_update().filter(pk=user.pk).first()
            if (
                current
                and self.user_can_authenticate(current)
                and not current.is_staff
                and not current.is_superuser
                and current.has_permanent_email
                and current.email == email
                and current.password == user.password
                and current.security_version == version
            ):
                return current
        return None

    async def aauthenticate(self, request, username=None, password=None, *, email=None, **kwargs):
        return await sync_to_async(self.authenticate)(
            request, username=username, password=password, email=email, **kwargs
        )
