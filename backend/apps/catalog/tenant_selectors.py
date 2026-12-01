"""Scoped reads for private offering management and the public service menu."""

from django.db.models import (
    Case,
    Exists,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Lower

from apps.accounts.services.authentication import public_users
from apps.tenants import medical
from apps.tenants.models import MemberStatus, StaffProfile, Tenant
from apps.tenants.publication import publishable_tenants
from apps.tenants.services import scoped_members

from .models import MEDICAL_CATEGORY, Profession, ServiceKind, ServiceTemplate, StaffService
from .selectors import active_entries


def member_offerings(tenant, member):
    allowed = scoped_members(tenant, member)
    return (
        StaffService.objects.filter(tenant=tenant, staff_profile_id__in=allowed.values("pk"))
        .select_related("tenant", "service__template", "staff_profile__membership")
        .order_by("pk")
    )


def templates(tenant, member, search, scope):
    category_links = ServiceTemplate.business_categories.through.objects.filter(
        servicetemplate_id=OuterRef("pk"),
        businesscategory_id=tenant.category_id,
        businesscategory__is_active=True,
    )
    profession_links = ServiceTemplate.professions.through.objects.filter(
        servicetemplate_id=OuterRef("pk"),
        profession__is_active=True,
        profession__staffprofession__staff_profile_id=member.pk,
    )
    existing = StaffService.objects.filter(
        tenant=tenant, staff_profile_id=member.pk, service__template_id=OuterRef("pk")
    ).values("pk")
    rows = active_entries(ServiceTemplate, search).annotate(
        category_match=Exists(category_links),
        profession_match=Exists(profession_links),
        existing_offering_id=Subquery(existing[:1]),
    )
    if tenant.category_id and tenant.category.slug == MEDICAL_CATEGORY:
        specialties = medical.matching_provider_specialties(tenant, member.pk)
        rows = rows.filter(
            category_match=True, is_medical_appointment=True, professions__in=specialties
        ).distinct()
    else:
        rows = rows.exclude(is_medical_appointment=True).exclude(
            business_categories__slug=MEDICAL_CATEGORY
        )
    if scope == "recommended":
        rows = rows.exclude(category_match=False, profession_match=False)
    return rows.annotate(
        relevance=Case(
            When(category_match=True, profession_match=True, then=Value(3)),
            When(category_match=True, then=Value(2)),
            When(profession_match=True, then=Value(1)),
            default=Value(0),
            output_field=IntegerField(),
        )
    ).order_by("-relevance", "sort_order", Lower("name"), "slug")


def eligible_providers(tenant_id):
    active_offering = medical.market_offerings(
        StaffService.objects.filter(
            tenant_id=tenant_id, staff_profile_id=OuterRef("pk"), is_active=True
        )
    )
    return StaffProfile.objects.filter(
        membership__tenant_id=tenant_id,
        membership__tenant_id__in=publishable_tenants().values("pk"),
        membership__status=MemberStatus.ACTIVE,
        membership__user_id__in=public_users().values("pk"),
        is_provider_enabled=True,
    ).filter(Exists(active_offering))


def public_profession_rows(tenant_id):
    medical_tenant = Tenant.objects.filter(pk=tenant_id, category__slug=MEDICAL_CATEGORY)
    specialties = medical.specialty_rows().filter(tenantmedicalspecialty__tenant_id=tenant_id)
    return Profession.objects.filter(is_active=True).filter(
        Q(Exists(medical_tenant), pk__in=specialties.values("pk"))
        | (~Q(Exists(medical_tenant)) & Q(medical_discipline__isnull=True))
    )


def public_provider_list(tenant_id):
    return (
        eligible_providers(tenant_id)
        .prefetch_related(
            Prefetch(
                "professions",
                queryset=public_profession_rows(tenant_id),
                to_attr="public_professions",
            )
        )
        .order_by("pk")
    )


def public_offerings(tenant_id, provider_id):
    return (
        medical.market_offerings(
            StaffService.objects.filter(
                tenant_id=tenant_id,
                staff_profile_id=provider_id,
                is_active=True,
                staff_profile_id__in=eligible_providers(tenant_id).values("pk"),
            )
        )
        .select_related("tenant", "service")
        .order_by("pk")
    )


def display_text(offering, lang):
    service = offering.service

    def effective(field):
        if offering.definition_kind == ServiceKind.TEMPLATE:
            value = getattr(offering, f"{field}_override")
            if value is not None:
                return value
        return getattr(service, field)

    name = effective("name")
    description = effective("description")
    if lang == "fa":
        name = effective("name_fa") or name
        localized = effective("description_fa")
        if localized or offering.description_fa_override == "":
            description = localized
    return name, description
