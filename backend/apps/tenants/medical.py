"""Medical market rules shared by onboarding, moderation, and public reads."""

from django.conf import settings
from django.db import connection
from django.db.models import Exists, OuterRef, Q

from apps.catalog.models import MEDICAL_CATEGORY, MedicalDiscipline, Profession, StaffService

from .models import MedicalBusinessType, TenantMedicalSpecialty

PRACTICE_DISCIPLINES = {
    MedicalBusinessType.MEDICAL_PRACTICE: (MedicalDiscipline.MEDICAL,),
    MedicalBusinessType.MEDICAL_CLINIC: (MedicalDiscipline.MEDICAL, MedicalDiscipline.ALLIED),
    MedicalBusinessType.DENTAL_PRACTICE: (MedicalDiscipline.DENTAL,),
    MedicalBusinessType.DENTAL_CLINIC: (MedicalDiscipline.DENTAL,),
    MedicalBusinessType.ALLIED_HEALTH_PRACTICE: (MedicalDiscipline.ALLIED,),
    MedicalBusinessType.ALLIED_HEALTH_CENTER: (MedicalDiscipline.ALLIED,),
}


def lock_catalog_policy(*, exclusive=False):
    """Acquire before tenant rows so catalog changes can withdraw affected publications."""
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {function}(%s)", [3_042_571_677_381])


def publication_enabled():
    return not settings.PRODUCTION and settings.MEDICAL_DEVELOPMENT_PUBLICATION


def specialty_rows():
    return Profession.objects.filter(
        is_active=True,
        medical_discipline__isnull=False,
        business_categories__slug=MEDICAL_CATEGORY,
        business_categories__is_active=True,
    )


def valid_classification(kind, disciplines):
    return (
        kind in PRACTICE_DISCIPLINES
        and bool(disciplines)
        and disciplines <= set(PRACTICE_DISCIPLINES[kind])
        and (kind != MedicalBusinessType.MEDICAL_CLINIC or MedicalDiscipline.MEDICAL in disciplines)
    )


def eligible_classifications(tenants):
    links = TenantMedicalSpecialty.objects.filter(tenant_id=OuterRef("pk"))
    allowed_professions = specialty_rows().values("pk")
    accepted = Q(pk__in=[])
    for kind, disciplines in PRACTICE_DISCIPLINES.items():
        valid_links = links.filter(
            profession_id__in=allowed_professions, profession__medical_discipline__in=disciplines
        )
        matching = (
            Q(medical_business_type=kind)
            & Q(Exists(valid_links))
            & ~Q(
                Exists(
                    links.exclude(pk__in=valid_links_for_tenants(allowed_professions, disciplines))
                )
            )
        )
        if kind == MedicalBusinessType.MEDICAL_CLINIC:
            matching &= Q(
                Exists(valid_links.filter(profession__medical_discipline=MedicalDiscipline.MEDICAL))
            )
        accepted |= matching
    return tenants.filter(accepted)


def valid_links_for_tenants(professions, disciplines):
    return TenantMedicalSpecialty.objects.filter(
        profession_id__in=professions, profession__medical_discipline__in=disciplines
    ).values("pk")


def matching_provider_specialties(tenant, profile):
    return specialty_rows().filter(
        tenantmedicalspecialty__tenant=tenant, staffprofession__staff_profile=profile
    )


def market_offerings(rows):
    """Filter active listings and test the same rules in catalog withdrawal."""
    specialties = specialty_rows().filter(
        tenantmedicalspecialty__tenant_id=OuterRef("tenant_id"),
        staffprofession__staff_profile_id=OuterRef("staff_profile_id"),
    )
    matching_template = specialties.filter(service_templates=OuterRef("service__template_id"))
    usable_medical = Q(Exists(specialties)) & (
        Q(service__template__isnull=True)
        | (
            Q(
                service__template__is_medical_appointment=True,
                service__template__is_active=True,
                service__template__business_categories__slug=MEDICAL_CATEGORY,
            )
            & Q(Exists(matching_template))
        )
    )
    return rows.filter(
        (Q(tenant__category__slug=MEDICAL_CATEGORY) & usable_medical)
        | (
            ~Q(tenant__category__slug=MEDICAL_CATEGORY)
            & ~Q(service__template__is_medical_appointment=True)
            & ~Q(service__template__business_categories__slug=MEDICAL_CATEGORY)
        )
    )


def invalid_active_offerings():
    rows = StaffService.objects.filter(is_active=True, tenant__category__slug=MEDICAL_CATEGORY)
    return rows.exclude(pk__in=market_offerings(rows).values("pk"))
