from io import StringIO

import pytest
from apps.accounts.models import OwnerIdentity, User
from apps.catalog.models import BusinessCategory
from apps.locations.models import City, Country, Region
from apps.notifications.models import NotificationDelivery
from apps.tenants.demo_ids import DEMO_IDS
from apps.tenants.demo_tenants import DEMO_OWNER, connected_identity, manifest
from apps.tenants.models import Tenant
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from tests.tenants.test_tenants_postgresql import account, public_session

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


def test_guarded_demo_and_its_public_projections(settings, monkeypatch):
    settings.LANDING_DEMO_ENABLED = True
    settings.TESTING = False
    settings.OWNER_IDENTITY_COLLECTION_ENABLED = False
    settings.OWNER_IDENTITY_ACTIVE_KEY_ID = "synthetic"
    settings.OWNER_IDENTITY_KEYS = {"synthetic": b"T" * 32}
    country = Country.objects.create(code="IR", name="Test country")
    for row in manifest():
        BusinessCategory.objects.get_or_create(
            slug=row["category"], defaults={"name": "Demo category"}
        )
        region = Region.objects.create(
            country=country, name="Synthetic province", iran_source_id=row["province"]
        )
        City.objects.create(
            region=region,
            name="Synthetic city",
            name_fa="شهر نمونه",
            timezone="Asia/Tehran",
            iran_source_id=row["city"],
            iran_county_id=region.pk,
            iran_district_id=region.pk,
        )
    reviewer = User.objects.create_superuser(
        username="demo-test-reviewer", password="SyntheticTestPassword"
    )
    settings.SITE_OWNER_USER_ID = reviewer.pk
    address, port, database, session_role, effective_role = connected_identity()
    output = StringIO()
    # A disposable CI container sees its bridge endpoint behind the loopback
    # forwarding port. Exercise the real default rejection before simulating
    # only the local transport identity for the domain writes.
    if address not in {"127.0.0.1", "::1"}:
        with pytest.raises(CommandError, match="requires loopback PostgreSQL"):
            call_command(
                "seed_demo_tenants",
                expect_host=address,
                expect_port=port,
                expect_database=database,
                expect_role=effective_role,
                apply=True,
            )
        address = "127.0.0.1"
        monkeypatch.setattr(
            "apps.tenants.demo_tenants.connected_identity",
            lambda: (address, port, database, session_role, effective_role),
        )
    expected = {
        "expect_host": address,
        "expect_port": port,
        "expect_database": database,
        "expect_role": effective_role,
        "reviewer_id": reviewer.pk,
        "stdout": output,
    }
    with pytest.raises(CommandError, match="identity does not match"):
        call_command(
            "seed_demo_tenants", **(expected | {"expect_database": "wrong-target", "apply": True})
        )
    call_command("seed_demo_tenants", **expected, dry_run=True)
    assert not Tenant.objects.filter(pk__in=DEMO_IDS).exists()
    call_command("seed_demo_tenants", **expected, apply=True)
    revisions = dict(Tenant.objects.filter(pk__in=DEMO_IDS).values_list("pk", "revision"))
    assert set(revisions) == set(DEMO_IDS)
    assert OwnerIdentity.objects.get(user__email=DEMO_OWNER).status == OwnerIdentity.Status.APPROVED
    assert not NotificationDelivery.objects.exists()
    call_command("seed_demo_tenants", **expected, apply=True)
    assert dict(Tenant.objects.filter(pk__in=DEMO_IDS).values_list("pk", "revision")) == revisions
    with CaptureQueriesContext(connection) as queries:
        response = Client().get("/fa/")
    assert response.content.count(b"<article") == 6
    assert len(queries.captured_queries) == 1
    directory = "/api/v1/tenants/directory/?lang=fa"
    assert Client().get(directory).status_code == 403
    customer = public_session(account())
    listing = customer.get(directory).json()["results"]
    assert len(listing) == 6
    assert all(item["is_demo"] and item["city"] == "شهر نمونه" for item in listing)
    detail = f"/api/v1/tenants/public/{next(iter(revisions))}/"
    assert customer.get(detail).status_code == 200
    settings.PRODUCTION = True
    assert not customer.get(directory).json()["results"]
    assert customer.get(detail).status_code == 404
    settings.PRODUCTION = False
    call_command("seed_demo_tenants", **expected, cleanup=True, dry_run=True)
    assert Tenant.objects.filter(pk__in=DEMO_IDS).count() == 6
    call_command("seed_demo_tenants", **expected, cleanup=True, apply=True)
    assert Tenant.objects.filter(pk__in=DEMO_IDS, status="ARCHIVED").count() == 6
    assert not customer.get(directory).json()["results"]
    call_command("seed_demo_tenants", **expected, cleanup=True, apply=True)
    assert City.objects.count() == 6
    assert User.objects.filter(pk=reviewer.pk).exists()
