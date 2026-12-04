from django.conf import settings
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError


def is_site_owner(user):
    return bool(
        user
        and user.is_authenticated
        and user.pk == settings.SITE_OWNER_USER_ID
        and user.is_active
        and user.is_staff
        and user.is_superuser
        and user.retired_at is None
    )


class SiteOwnerLogin(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not is_site_owner(user):
            raise ValidationError(self.error_messages["invalid_login"], code="invalid_login")


class SiteOwnerAdmin(AdminSite):
    login_form = SiteOwnerLogin

    def has_permission(self, request):
        return is_site_owner(request.user)
