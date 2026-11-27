from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_http_methods

from . import media, services
from .models import (
    BusinessImage,
    BusinessLocation,
    Invitation,
    Membership,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
)


class InspectionAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ModerationInput(forms.Form):
    decision = forms.ChoiceField(
        choices=[(action, action.title()) for action in ("approve", "reject", "suspend", "restore")]
    )
    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    reason = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Select a reason when rejecting or suspending"),
            ("incomplete", "Incomplete information"),
            ("address", "Address needs correction"),
            ("public_content", "Public content needs correction"),
            ("policy", "Policy review"),
        ],
    )
    note = forms.CharField(required=False, max_length=500, widget=forms.Textarea)

    def clean(self):
        values = super().clean()
        if values.get("decision") in ("reject", "suspend") and not values.get("reason"):
            self.add_error("reason", "Select a reason.")
        return values


@admin.register(Tenant)
class TenantAdmin(InspectionAdmin):
    list_display = ("name", "status", "mode", "status_changed_at", "moderation_link")
    list_filter = ("status", "mode")
    search_fields = ("name", "id__exact")
    readonly_fields = ("moderation_link",)

    def get_readonly_fields(self, request, obj=None):
        return (*[field.name for field in Tenant._meta.fields], "moderation_link")

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) or request.user.has_perm(
            "tenants.moderate_tenant"
        )

    @admin.display(description="Review")
    def moderation_link(self, tenant):
        return format_html(
            '<a href="{}">Review business</a>', reverse("admin:tenants_review", args=[tenant.pk])
        )

    def get_urls(self):
        return [
            path(
                "<uuid:tenant_id>/review/",
                self.admin_site.admin_view(require_http_methods(["GET", "POST"])(self.review)),
                name="tenants_review",
            ),
            path(
                "<uuid:tenant_id>/review/images/<uuid:image_id>/",
                self.admin_site.admin_view(require_http_methods(["GET"])(self.review_image)),
                name="tenants_review_image",
            ),
            *super().get_urls(),
        ]

    def review(self, request, tenant_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        tenant = get_object_or_404(Tenant, pk=tenant_id)
        can_moderate = request.user.has_perm("tenants.moderate_tenant")
        form = ModerationInput(initial={"revision": tenant.revision})
        if request.method == "POST":
            if not can_moderate:
                raise PermissionDenied
            form = ModerationInput(request.POST)
            if form.is_valid():
                try:
                    services.moderate(request.user, tenant_id, **form.cleaned_data)
                except services.TenantError as error:
                    form.add_error(None, f"Unable to apply moderation: {error.code}.")
                else:
                    self.message_user(request, "Moderation updated.", messages.SUCCESS)
                    return redirect("admin:tenants_review", tenant_id)
        return TemplateResponse(
            request,
            "admin/tenants/tenant/review.html",
            {
                **self.admin_site.each_context(request),
                "title": "Review business",
                "tenant": tenant,
                "form": form,
                "can_moderate": can_moderate,
                "location": services.location_for(tenant),
                "images": tenant.images.filter(media_object__tenant=tenant),
            },
        )

    def review_image(self, request, tenant_id, image_id):
        tenant = get_object_or_404(Tenant, pk=tenant_id)
        if not self.has_view_permission(request, tenant):
            raise PermissionDenied
        try:
            return media.image_response(media.image_for(tenant, image_id))
        except services.TenantError as error:
            raise Http404 from error


@admin.register(Invitation)
class InvitationAdmin(InspectionAdmin):
    fields = (
        "id",
        "tenant",
        "inviter",
        "requested_role",
        "status",
        "created_at",
        "expires_at",
        "resolved_at",
    )
    readonly_fields = fields
    list_display = ("id", "tenant", "requested_role", "status", "expires_at")


@admin.register(BusinessImage)
class ImageAdmin(InspectionAdmin):
    fields = ("tenant", "position", "is_cover", "created_at")
    readonly_fields = fields


for model in (BusinessLocation, Membership, StaffProfile, TenantAuditEvent):
    admin.site.register(model, InspectionAdmin)
