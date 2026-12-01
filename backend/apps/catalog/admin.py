from uuid import UUID

from django import forms
from django.contrib import admin, messages
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.utils.translation import gettext_lazy as _

from apps.tenants import medical
from apps.tenants.services import withdraw_invalid_medical_publications

from .models import (
    TEMPLATE_NAME_CONSTRAINT,
    BusinessCategory,
    Profession,
    Service,
    ServiceTemplate,
    StaffService,
)
from .text import normalized_text


class CatalogTextField(forms.CharField):
    def to_python(self, value):
        return normalized_text(
            super().to_python(value), multiline=isinstance(self.widget, forms.Textarea)
        )


class CatalogAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("slug", "name", "name_fa")
    readonly_fields = ("id", "created_at", "updated_at")

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields if obj is None else (*self.readonly_fields, "slug")

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name in {"name", "name_fa", "description", "description_fa"}:
            kwargs["form_class"] = CatalogTextField
            if db_field.name.startswith("description"):
                kwargs["widget"] = forms.Textarea
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method != "POST":
            return super().changeform_view(request, object_id, form_url, extra_context)
        try:
            with transaction.atomic():
                medical.lock_catalog_policy(exclusive=True)
                return super().changeform_view(request, object_id, form_url, extra_context)
        except IntegrityError as error:
            constraint = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
            slug_constraint = f"{self.model._meta.db_table}_slug_uniq"
            if constraint not in {slug_constraint, TEMPLATE_NAME_CONSTRAINT}:
                raise
            self.message_user(
                request, "An entry with this slug or name already exists.", level=messages.ERROR
            )
            return HttpResponseRedirect(request.path)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        withdraw_invalid_medical_publications()


@admin.register(BusinessCategory)
class BusinessCategoryAdmin(CatalogAdmin):
    filter_horizontal = ("professions",)


@admin.register(Profession)
class ProfessionAdmin(CatalogAdmin):
    list_filter = (*CatalogAdmin.list_filter, "medical_discipline")


@admin.register(ServiceTemplate)
class ServiceTemplateAdmin(CatalogAdmin):
    list_display = (*CatalogAdmin.list_display, "suggested_duration_minutes")
    list_filter = (*CatalogAdmin.list_filter, "business_categories", "professions")
    filter_horizontal = ("business_categories", "professions")

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return fields if obj is None else (*fields, "is_medical_appointment")


class OfferingInspection(admin.ModelAdmin):
    actions = None

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm(f"catalog.view_{self.opts.model_name}")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Service)
class ServiceInspection(OfferingInspection):
    fields = (
        "id",
        "tenant",
        "kind",
        "template",
        "name",
        "name_fa",
        "description",
        "description_fa",
        "created_at",
        "updated_at",
    )
    readonly_fields = fields
    list_display = ("id", "tenant", "name", "kind", "updated_at")
    list_filter = ("kind",)
    search_fields = ("name",)

    def get_search_results(self, request, queryset, search_term):
        try:
            identifier = UUID(search_term)
        except ValueError:
            return super().get_search_results(request, queryset, search_term)
        return queryset.filter(Q(pk=identifier) | Q(tenant_id=identifier)), False


@admin.register(StaffService)
class StaffServiceInspection(OfferingInspection):
    fields = (
        "id",
        "tenant",
        "provider_reference",
        "service",
        "is_active",
        "price_tomans",
        "duration_minutes",
        "buffer_before_minutes",
        "buffer_after_minutes",
        "revision",
        "created_at",
        "updated_at",
    )
    readonly_fields = fields
    list_display = (
        "id",
        "tenant",
        "provider_reference",
        "is_active",
        "price_tomans",
        "updated_at",
    )
    list_filter = ("is_active", "definition_kind")
    list_select_related = ("tenant",)
    search_fields = ("id",)

    def get_search_results(self, request, queryset, search_term):
        if not search_term:
            return queryset, False
        try:
            identifier = UUID(search_term)
        except ValueError:
            return queryset.none(), False
        return queryset.filter(
            Q(pk=identifier) | Q(tenant_id=identifier) | Q(staff_profile_id=identifier)
        ), False

    @admin.display(description=_("Provider UUID"))
    def provider_reference(self, obj):
        return obj.staff_profile_id
