from uuid import uuid4

from apps.accounts.models import OwnerIdentity
from apps.locations.models import City, Country, Region
from apps.tenants.models import BusinessLocation, Role, TenantLegalDetails
from django.utils import timezone


def iran_geography():
    country, _ = Country.objects.get_or_create(code="IR", defaults={"name": "Iran"})
    source = int.from_bytes(uuid4().bytes[:4], "big") + 1
    region = Region.objects.create(country=country, name="Example province", iran_source_id=source)
    city = City.objects.create(
        region=region,
        name="Example city",
        timezone="Asia/Tehran",
        iran_source_id=source,
        iran_county_id=source,
        iran_district_id=source,
    )
    return country, region, city


def approve_owner(tenant):
    owner_id = tenant.memberships.get(role=Role.OWNER).user_id
    OwnerIdentity.objects.update_or_create(
        user_id=owner_id,
        defaults={
            "status": OwnerIdentity.Status.APPROVED,
            "key_id": "fixture",
            "nonce": b"\0" * 12,
            "ciphertext": b"\0" * 26,
            "submitted_at": timezone.now(),
            "reviewed_at": timezone.now(),
        },
    )


def add_ready_address(tenant):
    country, region, city = iran_geography()
    BusinessLocation.objects.create(
        tenant=tenant,
        city=city,
        region=region,
        address="1 Example Street",
        postal_code="0123456789",
        has_building_number=False,
        address_confirmed_at=timezone.now(),
    )
    TenantLegalDetails.objects.create(tenant=tenant, legal_type="NATURAL_PERSON")
    approve_owner(tenant)
    return country, region, city
