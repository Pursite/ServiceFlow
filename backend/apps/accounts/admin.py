from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class AccountAdmin(UserAdmin):
    """Allow staff provisioning only through the explicit management command."""

    list_display = ("username", "is_staff", "is_active", "retired_at")
    list_filter = ("is_staff", "is_active")
    search_fields = ("username",)
    filter_horizontal = ()
    fieldsets = (
        (None, {"fields": ("username",)}),
        (
            "Account status",
            {"fields": ("is_staff", "is_superuser", "is_active", "retired_at", "security_version")},
        ),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    readonly_fields = (
        "username",
        "is_staff",
        "is_superuser",
        "is_active",
        "retired_at",
        "security_version",
        "last_login",
        "date_joined",
    )

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
