import pytest
from apps.accounts.models import User
from apps.catalog.models import BusinessCategory, Profession, StaffService
from apps.tenants import services
from apps.tenants.invitations import can_accept
from apps.tenants.models import Role, Tenant, TenantAuditEvent, TenantStatus
from apps.tenants.publication import is_published
from django.core.management import call_command
from django.test import Client
from tests.catalog.test_tenant_catalog_postgresql import add_offering, provision

from .iran_fixtures import approve_owner, iran_geography
from .test_tenants_postgresql import account, draft, public_session, write

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


@pytest.fixture
def medical_data():
    call_command("seed_catalog", verbosity=0)
    return iran_geography()


def medical_workspace(owner, geographic, kind, specialties, *, mode):
    _, region, city = geographic
    item, etag = draft(owner)
    tenant = Tenant.objects.get(pk=item["id"])
    base = f"{tenant.pk}/"
    profile = write(
        owner,
        "patch",
        base + "profile/",
        {
            "name": "Synthetic outpatient practice",
            "description": "Visits with the practice providers.",
            "category_slug": "medical-dental",
            "contact_phone": "۰۲۱۲۲۲۲۰۰۰۰",
            "medical_business_type": kind,
            "medical_specialty_slugs": specialties,
        },
        etag=etag,
    )
    assert profile.status_code == 200, profile.content
    mode_result = write(owner, "put", base + "mode/", {"mode": mode}, etag=profile["ETag"])
    location = write(
        owner,
        "put",
        base + "location/",
        {
            "region_id": region.pk,
            "city_id": str(city.pk),
            "address": "Example address",
            "postal_code": "0123456789",
            "has_building_number": False,
        },
        etag=mode_result["ETag"],
    )
    legal = write(
        owner,
        "put",
        base + "legal-details/",
        {"legal_type": "NATURAL_PERSON"},
        etag=location["ETag"],
    )
    approve_owner(tenant)
    completed = write(owner, "post", base + "registration/complete/", etag=legal["ETag"])
    assert completed.status_code == 200, completed.content
    tenant.refresh_from_db()
    return tenant, tenant.memberships.get(role=Role.OWNER)


@pytest.mark.parametrize(
    ("mode", "kind", "specialties"),
    [
        ("SOLO", "DENTAL_PRACTICE", ["general-dentistry"]),
        ("TEAM", "MEDICAL_CLINIC", ["dermatology", "physiotherapy"]),
    ],
)
def test_reviewed_medical_publication_and_provider_owned_templates(
    medical_data, settings, mode, kind, specialties
):
    owner = public_session(account())
    tenant, membership = medical_workspace(owner, medical_data, kind, specialties, mode=mode)
    base = f"{tenant.pk}/"
    provider = membership.staff
    member_browser = owner
    if mode == "TEAM":
        user = account()
        provider = provision(tenant, user, Role.EMPLOYEE)
        member_browser = public_session(user)
        assert not membership.staff.is_provider_enabled
    assert (
        write(
            owner, "put", base + f"members/{provider.pk}/provider-eligibility/", {"enabled": True}
        ).status_code
        == 409
    )
    wrong = write(
        owner, "put", base + f"members/{provider.pk}/professions/", {"profession_slugs": ["barber"]}
    )
    assert wrong.status_code == 409
    assigned = write(
        owner,
        "put",
        base + f"members/{provider.pk}/professions/",
        {"profession_slugs": specialties},
    )
    assert assigned.status_code == 200, assigned.content
    enabled = write(
        owner, "put", base + f"members/{provider.pk}/provider-eligibility/", {"enabled": True}
    )
    assert enabled.status_code == 200, enabled.content
    wrong_template = add_offering(member_browser, base + "catalog/", "mens-haircut", is_active=True)
    assert wrong_template.status_code == 409
    created = add_offering(
        member_browser,
        base + "catalog/",
        "medical-initial-consultation",
        price_tomans="۷۵۰۰۰",
        is_active=True,
    )
    assert created.status_code == 201, created.content
    assert not can_accept(tenant)
    sent = write(owner, "post", base + "moderation/submit/", etag=f'"{tenant.revision}"')
    assert sent.status_code == 200, sent.content
    reviewer = User.objects.create(username="medical-review", is_staff=True, is_superuser=True)
    settings.SITE_OWNER_USER_ID = reviewer.pk
    with pytest.raises(services.TenantError) as error:
        services.moderate(reviewer, tenant.pk, "approve", sent.json()["revision"])
    assert error.value.code == "medical_publication_disabled"
    settings.MEDICAL_DEVELOPMENT_PUBLICATION = True
    tenant = services.moderate(reviewer, tenant.pk, "approve", sent.json()["revision"])
    assert is_published(tenant)
    menu = Client().get(
        f"/api/v1/tenants/public/{tenant.pk}/providers/{provider.pk}/services/?lang=fa"
    )
    assert menu.status_code == 200, menu.content
    assert menu.json()["results"][0]["price_tomans"] == "75000"
    assert menu.json()["results"][0]["price_unit"] == "TOMAN"
    if mode == "TEAM":
        assert can_accept(tenant)
    settings.PRODUCTION = True
    assert not is_published(tenant)
    assert Client().get(f"/api/v1/tenants/public/{tenant.pk}/").status_code == 404


def test_catalog_retirement_withdraws_approval_and_needs_review(medical_data, settings):
    settings.MEDICAL_DEVELOPMENT_PUBLICATION = True
    owner = public_session(account())
    tenant, _ = medical_workspace(
        owner, medical_data, "MEDICAL_PRACTICE", ["dermatology"], mode="SOLO"
    )
    sent = write(owner, "post", f"{tenant.pk}/moderation/submit/", etag=f'"{tenant.revision}"')
    reviewer = User.objects.create(username="catalog-review", is_staff=True, is_superuser=True)
    settings.SITE_OWNER_USER_ID = reviewer.pk
    tenant = services.moderate(reviewer, tenant.pk, "approve", sent.json()["revision"])
    profession = Profession.objects.get(slug="dermatology")
    browser = Client()
    browser.force_login(reviewer)
    url = f"/admin/catalog/profession/{profession.pk}/change/"
    form = {
        "name": profession.name,
        "name_fa": profession.name_fa,
        "description": profession.description,
        "description_fa": profession.description_fa,
        "sort_order": profession.sort_order,
        "medical_discipline": profession.medical_discipline,
        "_save": "Save",
    }
    assert browser.post(url, form).status_code == 302
    tenant.refresh_from_db()
    assert tenant.status == TenantStatus.DRAFT
    assert TenantAuditEvent.objects.filter(
        tenant=tenant, event_type="medical_catalog_withdrawn"
    ).exists()
    assert browser.post(url, {**form, "is_active": "on"}).status_code == 302
    assert not is_published(tenant)


def test_nonmedical_tenant_cannot_use_medical_templates_or_assignments(medical_data):
    owner = public_session(account())
    item, etag = draft(owner)
    base = item["id"] + "/"
    invalid = write(
        owner,
        "patch",
        base + "profile/",
        {
            "category_slug": "mens-barbershop",
            "medical_business_type": "MEDICAL_CLINIC",
            "medical_specialty_slugs": ["dermatology"],
        },
        etag=etag,
    )
    assert invalid.status_code == 400
    result = write(
        owner, "patch", base + "profile/", {"category_slug": "mens-barbershop"}, etag=etag
    )
    assert result.status_code == 200
    invalid = write(
        owner,
        "put",
        base + f"members/{item['membership_id']}/professions/",
        {"profession_slugs": ["dermatology"]},
    )
    assert invalid.status_code == 400
    created = add_offering(owner, base + "catalog/", "medical-aesthetic-consultation")
    assert created.status_code == 409
    assert not StaffService.objects.filter(tenant_id=item["id"]).exists()
    assert BusinessCategory.objects.filter(slug="medical-dental").exists()
