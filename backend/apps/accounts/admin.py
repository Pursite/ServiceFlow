from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from apps.common.api_messages import api_message

from .models import OwnerIdentity, User
from .services import owner_identity
from .services.errors import AccountError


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


@admin.register(OwnerIdentity)
class OwnerIdentityAdmin(admin.ModelAdmin):
    list_display = ("user_id", "status", "submitted_at")
    list_display_links = ("user_id",)
    list_filter = ("status",)
    actions = None

    def has_view_permission(self, request, obj=None):
        return owner_identity.reviewer_allowed(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @method_decorator(require_http_methods(["GET", "POST"]))
    def change_view(self, request, object_id, form_url="", extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        row = get_object_or_404(OwnerIdentity.objects.select_related("user"), pk=object_id)
        context = {
            **self.admin_site.each_context(request),
            "title": _("Review submitted owner details"),
        }
        try:
            if request.method == "POST":
                action = request.POST.get("action")
                revision = request.POST.get("revision", "")
                if len(revision) > 19 or not revision.isascii() or not revision.isdecimal():
                    raise AccountError("validation_error")
                owner_identity.review(
                    request.user, row.user_id, int(revision), action, request.POST.get("reason", "")
                )
                return redirect("admin:accounts_owneridentity_change", object_id)
            context["identity"] = owner_identity.reviewer_projection(request.user, row)
        except AccountError as error:
            context["error"] = api_message(error.code)
            return TemplateResponse(
                request, "admin/accounts/owner_identity.html", context, status=error.status
            )
        return TemplateResponse(request, "admin/accounts/owner_identity.html", context)

    def history_view(self, request, object_id, extra_context=None):
        raise PermissionDenied
