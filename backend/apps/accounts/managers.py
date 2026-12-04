from contextvars import ContextVar
from uuid import uuid4

from django.contrib.auth.models import UserManager as DjangoUserManager
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import timezone

from .identity import iran_mobile, normalize_email_address

superuser_id_receiver = ContextVar("superuser_id_receiver", default=None)


class UserManager(DjangoUserManager):
    use_in_migrations = False

    @classmethod
    def normalize_email(cls, email):
        return normalize_email_address(email) if email else None

    def _build_user(self, username, email, password, **extra_fields):
        user = self.model(
            username=self.model.normalize_username(username), email=email, **extra_fields
        )
        user.username = self.model._meta.get_field("username").clean(user.username, user)
        if password is None:
            user.set_unusable_password()
        else:
            if not 15 <= len(password) <= 128:
                raise ValidationError("Password length must be between 15 and 128 characters.")
            validate_password(password, user)
            user.set_password(password)
        return user

    def _build_public_user(
        self,
        username=None,
        email=None,
        password=None,
        *,
        email_verified_at=None,
        email_confirmation_expires_at=None,
        phone_number=None,
        phone_verified_at=None,
        **extra_fields,
    ):
        if username is not None:
            raise ValueError("Public accounts receive a generated username.")
        if any(
            extra_fields.pop(field, False) for field in ("is_staff", "is_superuser", "retired_at")
        ):
            raise ValueError("create_user creates public, non-retired accounts.")
        email = self.normalize_email(email)
        if email is None:
            if email_verified_at is not None or email_confirmation_expires_at is not None:
                raise ValueError("Email state requires an email address.")
        elif email_verified_at is not None and email_confirmation_expires_at is not None:
            raise ValueError("A verified email cannot have a pending reservation.")
        elif email_verified_at is None and password is None and phone_verified_at is None:
            raise ValueError("An unverified email requires a password or verified phone.")
        if email_confirmation_expires_at is not None and (
            password is None or email_confirmation_expires_at <= timezone.now()
        ):
            raise ValueError("An email reservation requires a password and a future expiry.")
        if (phone_number is None) != (phone_verified_at is None):
            raise ValueError("Phone number requires ownership verification.")
        if email is None and phone_number is None:
            raise ValueError("A public account requires an email reservation or verified identity.")
        return self._build_user(
            f"sf-{uuid4().hex}",
            email,
            password,
            email_verified_at=email_verified_at,
            email_confirmation_expires_at=email_confirmation_expires_at,
            phone_number=iran_mobile(phone_number) if phone_number is not None else None,
            phone_verified_at=phone_verified_at,
            **extra_fields,
        )

    def create_user(self, username=None, email=None, password=None, **extra_fields):
        user = self._build_public_user(username, email, password, **extra_fields)
        user.save(using=self._db)
        return user

    async def acreate_user(self, username=None, email=None, password=None, **extra_fields):
        user = self._build_public_user(username, email, password, **extra_fields)
        await user.asave(using=self._db)
        return user

    def _build_superuser(self, username, email=None, password=None, **extra_fields):
        if not username or not password:
            raise ValidationError("Superuser provisioning requires a username and password.")
        if email is not None or any(
            key in extra_fields
            for key in (
                "email_verified_at",
                "email_confirmation_expires_at",
                "phone_number",
                "phone_verified_at",
                "retired_at",
            )
        ):
            raise ValueError("Superuser provisioning does not accept public identities.")
        for field in ("is_staff", "is_superuser", "is_active"):
            if extra_fields.setdefault(field, True) is not True:
                raise ValueError(f"Superuser requires {field}=True.")
        return self._build_user(username, None, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        user = self._build_superuser(username, email, password, **extra_fields)
        user.save(using=self._db)
        receiver = superuser_id_receiver.get()
        if receiver is not None:
            receiver(user.pk)
        return user

    async def acreate_superuser(self, username, email=None, password=None, **extra_fields):
        user = self._build_superuser(username, email, password, **extra_fields)
        await user.asave(using=self._db)
        return user
