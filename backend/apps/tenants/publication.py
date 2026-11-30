"""The shared business publication query used by public and invitation surfaces."""

from django.db.models import Exists, F, OuterRef

from apps.accounts.models import OwnerIdentity
from apps.accounts.services.authentication import public_users
from apps.locations.selectors import active_cities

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
    return rows if demos_enabled() else rows.exclude(pk__in=DEMO_IDS)


def is_published(tenant):
    return (
        tenant.status == TenantStatus.APPROVED
        and publishable_tenants().filter(pk=tenant.pk).exists()
    )
