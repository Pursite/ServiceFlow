from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.accounts.services.owner_identity import reviewer_allowed
from apps.catalog.text import localized_name
from apps.common.api_messages import api_message

from . import media, payout, services
from .models import (
    BusinessImage,
    BusinessLocation,
    Invitation,
    Membership,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
    TenantPayoutAccount,
    TenantStatus,
)

MODERATION_LABELS = {
    TenantStatus.DRAFT: _("Draft"),
    TenantStatus.PENDING_REVIEW: _("Pending review"),
    TenantStatus.APPROVED: _("Approved"),
    TenantStatus.REJECTED: _("Rejected"),
    TenantStatus.SUSPENDED: _("Suspended"),
    TenantStatus.ARCHIVED: _("Archived"),
}


class InspectionAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ModerationInput(forms.Form):
    decision = forms.ChoiceField(
        label=_("Decision"),
        choices=[
            ("approve", _("Approve")),
            ("reject", _("Reject")),
            ("suspend", _("Suspend")),
            ("restore", _("Restore")),
        ],
    )
    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    reason = forms.ChoiceField(
        required=False,
        label=_("Reason"),
        choices=[
            ("", _("Select a reason when rejecting or suspending")),
            ("incomplete", _("Incomplete information")),
            ("address", _("Address needs correction")),
            ("public_content", _("Public content needs correction")),
            ("policy", _("Policy review")),
        ],
    )
    note = forms.CharField(label=_("Note"), required=False, max_length=500, widget=forms.Textarea)

    def clean(self):
        values = super().clean()
        if values.get("decision") in ("reject", "suspend") and not values.get("reason"):
            self.add_error("reason", _("Select a reason."))
        return values


@admin.register(Tenant)
class TenantAdmin(InspectionAdmin):
    list_display = ("name", "moderation_status", "mode", "status_changed_at", "moderation_link")
    list_filter = ("status", "mode")
    search_fields = ("name", "id__exact")
    readonly_fields = ("moderation_link",)

    def get_readonly_fields(self, request, obj=None):
        return (*[field.name for field in Tenant._meta.fields], "moderation_link")

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj) or request.user.has_perm(
            "tenants.moderate_tenant"
        )

    @admin.display(description=_("Moderation status"), ordering="status")
    def moderation_status(self, tenant):
        return MODERATION_LABELS.get(tenant.status, _("Unavailable"))

    @admin.display(description=_("Review"))
    def moderation_link(self, tenant):
        return format_html(
            '<a href="{}">{}</a>',
            reverse("admin:tenants_review", args=[tenant.pk]),
            _("Review business"),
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
                    form.add_error(None, api_message(error.code))
                else:
                    self.message_user(request, _("Moderation updated."), messages.SUCCESS)
                    return redirect("admin:tenants_review", tenant_id)
        return TemplateResponse(
            request,
            "admin/tenants/tenant/review.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Review business"),
                "tenant": tenant,
                "moderation_status": self.moderation_status(tenant),
                "form": form,
                "can_moderate": can_moderate,
                "location": services.location_for(tenant),
                "medical_specialties": [
                    localized_name(link.profession, request.LANGUAGE_CODE)
                    for link in tenant.medical_specialties.select_related("profession").order_by(
                        "profession__sort_order", "profession__slug"
                    )
                ],
                "legal": getattr(tenant, "legal_details", None)
                if request.user.has_perm("tenants.view_tenantlegaldetails")
                else None,
                "owner_identity_status": services.identity_status(tenant)
                if reviewer_allowed(request.user)
                else None,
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


@admin.register(TenantPayoutAccount)
class TenantPayoutAdmin(InspectionAdmin):
    list_display = ("tenant_id", "status", "submitted_at")
    list_display_links = ("tenant_id",)
    list_filter = ("status",)
    actions = None

    def has_view_permission(self, request, obj=None):
        return payout.reviewer_allowed(request.user)

    def history_view(self, request, object_id, extra_context=None):
        raise PermissionDenied

    @method_decorator(require_http_methods(["GET", "POST"]))
    @method_decorator(sensitive_post_parameters("evidence_sheba"))
    def change_view(self, request, object_id, form_url="", extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        row = get_object_or_404(TenantPayoutAccount.objects.select_related("tenant"), pk=object_id)
        context = {
            **self.admin_site.each_context(request),
            "title": _("Review tenant payout account"),
            "revision": row.revision,
        }
        status = 200
        try:
            if request.method == "POST":
                revision = request.POST.get("revision", "")
                if not revision.isascii() or not revision.isdecimal() or len(revision) > 19:
                    services.fail("validation_error", 400)
                payout.review(
                    request.user,
                    row.pk,
                    int(revision),
                    request.POST.get("decision", ""),
                    request.POST.get("reason", ""),
                    request.POST.get("evidence_sheba", ""),
                )
                return redirect("admin:tenants_tenantpayoutaccount_change", object_id)
            context["payout"] = payout.projection(row.tenant, row)
        except services.TenantError as error:
            status = error.status
            context["error"] = api_message(error.code)
        return TemplateResponse(
            request,
            "admin/tenants/payout_review.html",
            context,
            status=status,
            headers={"Cache-Control": "no-store"},
        )
