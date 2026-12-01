from copy import deepcopy

import pytest
from apps.accounts.models import User
from apps.locations.iran_cleanup import MODELS, advance, review, start
from apps.locations.iran_import import parse, publish, read_file
from apps.locations.models import City, Country, IranCatalogRelease, Region, UserLocationPreference
from apps.locations.selectors import active_cities, active_regions
from django.db import connection, transaction
from django.utils import timezone


@pytest.fixture
def dataset_rows():
    return (
        [{"id": 21, "name": "استان آزمایشی", "slug": "test-province", "tel_prefix": "000"}],
        [
            {
                "id": 101,
                "name": "شهر آزمایشی",
                "slug": "test-city",
                "province_id": 21,
                "county_id": 31,
                "district_id": 41,
            }
        ],
        {
            "provenance": "Synthetic test data",
            "provinces": {"21": "Test province"},
            "cities": {"101": "Test city"},
        },
    )


@pytest.mark.parametrize("invalid", ("duplicate", "parent", "partial_english", "schema", "id"))
def test_parse_rejects_invalid_dataset(dataset_rows, invalid):
    provinces, cities, english = deepcopy(dataset_rows)
    count = 1
    if invalid == "duplicate":
        cities += cities
        count = 2
    elif invalid == "parent":
        cities[0]["province_id"] = 91
    elif invalid == "partial_english":
        english["cities"].clear()
    elif invalid == "schema":
        cities[0]["zone_id"] = 99
    elif invalid == "id":
        cities[0]["district_id"] = False
    with pytest.raises(ValueError):
        parse(provinces, cities, english, counts=(1, count))


def test_read_file_rejects_corrupt_release_asset(tmp_path):
    (tmp_path / "cities-filtered.json").write_text("[]")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        read_file(tmp_path, "cities-filtered.json", "a" * 64)


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
def test_publication_preserves_mapped_and_protected_legacy_rows(dataset_rows):
    dataset = parse(*dataset_rows, counts=(1, 1), hashes={"fixture": "synthetic"})
    ir = Country.objects.create(code="IR", name="Iran")
    province = Region.objects.create(country=ir, name="استان آزمایشی")
    existing = City.objects.create(region=province, name="شهر آزمایشی")
    foreign = Country.objects.create(code="US", name="Foreign")
    protected = City.objects.create(name="Referenced", fallback_country=foreign)
    removable = City.objects.create(name="Unreferenced", fallback_country=foreign)
    user = User.objects.create_user(
        email="iran-import@example.invalid", email_verified_at=timezone.now()
    )
    UserLocationPreference.objects.create(user=user, city=protected)
    crosswalk = {"provinces": {"21": province.pk}, "cities": {"101": str(existing.pk)}}
    with transaction.atomic():
        assert publish(dataset, crosswalk)
        assert not publish(dataset, crosswalk)
        assert IranCatalogRelease.objects.filter(is_current=True).count() == 1
        assert [row.pk for row in active_regions()] == [province.pk]
        assert list(active_cities().values_list("pk", flat=True)) == [existing.pk]
        with connection.cursor() as cursor:
            plan = review(cursor, 1)
        run = start(plan["approval_fingerprint"], "reviewed-fixture-backup", 1)
        # A fresh invocation reads the same durable position after the first batch.
        after_first = advance(run.pk)
        resumed = start(run.pk, "reviewed-fixture-backup", 1)
        assert resumed.checkpoint == after_first.checkpoint
        while resumed.phase < len(MODELS):
            resumed = advance(resumed.pk)
        assert resumed.deleted == {"city": 1, "country": 0}
        assert advance(resumed.pk).deleted == resumed.deleted
    assert not City.objects.filter(pk=removable.pk).exists()
    assert UserLocationPreference.objects.get(user=user).city_id == protected.pk
    assert not Country.objects.get(code="US").is_active


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
def test_cleanup_aborts_when_geography_changes_after_approval(dataset_rows):
    dataset = parse(*dataset_rows, counts=(1, 1), hashes={"fixture": "synthetic"})
    assert publish(dataset, {})
    retired = Country.objects.create(code="US", name="Retired")
    old = City.objects.create(name="Legacy", fallback_country=retired)
    with connection.cursor() as cursor:
        plan = review(cursor, 1)
    run = start(plan["approval_fingerprint"], "reviewed-fixture-backup", 1)
    Country.objects.filter(pk=retired.pk).update(name="Changed")
    with pytest.raises(ValueError, match="changed"):
        advance(run.pk)
    assert City.objects.filter(pk=old.pk).exists()


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
@pytest.mark.parametrize("status", ["APPROVED", "PENDING_REVIEW"])
def test_catalog_replacement_withdraws_affected_business_until_new_review(
    dataset_rows, status, settings
):
    from apps.catalog.models import BusinessCategory
    from apps.tenants.models import Invitation, Tenant, TenantAuditEvent
    from tests.tenants.test_tenants_postgresql import (
        account,
        invite,
        public_session,
        setup_business,
        write,
    )

    settings.PHONE_OWNERSHIP_HMAC_KEY = b"G" * 32
    dataset = parse(*deepcopy(dataset_rows), counts=(1, 1), hashes={"fixture": "first"})
    assert publish(dataset, {})
    city = active_cities().get()
    category = BusinessCategory.objects.create(slug="replace-fixture", name="Synthetic")
    owner = public_session(account())
    data, _ = setup_business(owner, (city.region.country, city.region, city, None, category))
    tenant = Tenant.objects.get(pk=data["id"])
    Tenant.objects.filter(pk=tenant.pk).update(status=status)
    recipient = public_session(account("+989120000112"))
    created = invite(owner, tenant.pk, "+989120000112", "EMPLOYEE")
    assert created.status_code == 201
    invitation_id = created.json()[0]["id"]
    portal = f"/api/v1/tenants/public/{tenant.pk}/"

    provinces, cities, names = deepcopy(dataset_rows)
    cities[0]["id"] = 102
    names["cities"] = {"102": "Replacement city"}
    replacement = parse(provinces, cities, names, counts=(1, 1), hashes={"fixture": "second"})
    assert publish(replacement, {})
    current = Tenant.objects.get(pk=tenant.pk)
    assert current.status == "DRAFT" and current.revision == tenant.revision + 1
    assert current.location.address_confirmed_at is None
    assert current.location.city_id == city.pk
    assert (
        TenantAuditEvent.objects.filter(
            tenant=tenant, event_type="geographic_publication_withdrawn", actor=None
        ).count()
        == 1
    )
    assert Invitation.objects.filter(pk=invitation_id, status="PENDING").exists()
    assert recipient.get("/api/v1/tenants/me/invitations/").json()["results"] == []
    assert write(recipient, "post", f"me/invitations/{invitation_id}/accept/").status_code == 404

    assert publish(dataset, {})
    assert recipient.get(portal).status_code == 404
    assert (
        write(
            owner, "post", f"{tenant.pk}/moderation/submit/", etag=f'"{current.revision}"'
        ).status_code
        == 409
    )
    confirmed = write(
        owner,
        "put",
        f"{tenant.pk}/location/",
        {
            "region_id": city.region_id,
            "city_id": str(city.pk),
            "address": "Reconfirmed address",
            "postal_code": "0123456789",
            "has_building_number": False,
        },
        etag=f'"{current.revision}"',
    )
    assert confirmed.status_code == 200, confirmed.content
    assert recipient.get(portal).status_code == 404
    from tests.tenants.test_tenants_postgresql import review

    review(owner, tenant.pk)
    assert recipient.get(portal).status_code == 200
