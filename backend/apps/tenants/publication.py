"""The shared business publication query used by public and invitation surfaces."""

from django.db.models import Exists, F, OuterRef, Q

from apps.accounts.models import OwnerIdentity
from apps.accounts.services.authentication import public_users
from apps.catalog.models import MEDICAL_CATEGORY
from apps.locations.selectors import active_cities

from . import medical
from .demo_ids import DEMO_IDS, demos_enabled
from .models import Membership, MemberStatus, Role, Tenant, TenantStatus


def publishable_tenants():
    approved_owner = Membership.objects.filter(
        tenant_id=OuterRef("pk"),
        role=Role.OWNER,
        status=MemberStatus.ACTIVE,
        user_id__in=public_users().values("pk"),
        user__owneridentity__status=OwnerIdentity.Status.APPROVED,
    )
    rows = Tenant.objects.filter(
        Exists(approved_owner),
        status=TenantStatus.APPROVED,
        registration_completed_at__isnull=False,
        legal_details__isnull=False,
        location__address_confirmed_at__isnull=False,
        location__region_id=F("location__city__region_id"),
        location__city_id__in=active_cities().values("pk"),
    )
    if medical.publication_enabled():
        medical_ready = medical.eligible_classifications(
            Tenant.objects.filter(category__slug=MEDICAL_CATEGORY)
        )
        rows = rows.filter(
            ~Q(category__slug=MEDICAL_CATEGORY) | Q(pk__in=medical_ready.values("pk"))
        )
    else:
        rows = rows.exclude(category__slug=MEDICAL_CATEGORY)
    return rows if demos_enabled() else rows.exclude(pk__in=DEMO_IDS)


def is_published(tenant):
    return (
        tenant.status == TenantStatus.APPROVED
        and publishable_tenants().filter(pk=tenant.pk).exists()
    )
