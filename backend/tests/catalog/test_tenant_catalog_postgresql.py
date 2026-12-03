from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.accounts.services.authentication import public_user, public_users
from apps.catalog.models import (
    BusinessCategory,
    Profession,
    Service,
    ServiceKind,
    ServiceTemplate,
    StaffService,
)
from apps.catalog.tenant_selectors import public_provider_list
from apps.tenants.models import (
    Membership,
    Role,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
)
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client
from django.test.utils import CaptureQueriesContext
from tests.tenants.test_tenants_postgresql import (
    accept,
    account,
    draft,
    invite,
    public_session,
    write,
)

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


def provision(tenant, user, role):
    member = Membership.objects.create(tenant=tenant, user=user, role=role)
    return StaffProfile.objects.create(membership=member)


def terms(**overrides):
    return {"price_unit": "TOMAN", "price_tomans": "20", "duration_minutes": 30, **overrides}


def add_offering(browser, base, slug=None, *, key=None, **overrides):
    path = "me/offerings/custom/"
    extra = {"name": "Special cut"}
    if slug:
        path = "me/offerings/from-template/"
        extra = {"template_slug": slug}
    return write(browser, "post", base + path, terms(**(extra | overrides)), key=key or uuid4())


def assert_error(response, status, code):
    assert response.status_code == status, response.content
    assert response.json()["error"]["code"] == code


@pytest.fixture
def workspace():
    owner = public_session(account())
    item, etag = draft(owner)
    tenant = Tenant.objects.get(pk=item["id"])
    return owner, tenant, f"{tenant.pk}/catalog/", etag


@pytest.fixture
def template():
    return ServiceTemplate.objects.create(
        slug=f"test-{uuid4().hex}", name="Test provider haircut", name_fa="کوتاهی مو"
    )


def add_publishable_address(tenant, category):
    from django.utils import timezone
    from tests.tenants.iran_fixtures import add_ready_address

    add_ready_address(tenant)
    tenant.name = "Test salon"
    tenant.description = "Test business"
    tenant.contact_phone = "+989120000120"
    tenant.mode = "TEAM"
    tenant.category = category
    tenant.registration_completed_at = timezone.now()
    tenant.status = "APPROVED"
    tenant.save(
        update_fields=[
            "name",
            "description",
            "contact_phone",
            "mode",
            "category",
            "registration_completed_at",
            "status",
        ]
    )


def test_independent_terms_owner_override_and_public_menu(workspace, template):
    owner, tenant, base, etag = workspace
    tenant.refresh_from_db()
    category = BusinessCategory.objects.create(slug="test-provider-category", name="Test category")
    unrelated = BusinessCategory.objects.create(slug="test-provider-other", name="Other category")
    template.business_categories.add(unrelated)
    profession = Profession.objects.create(
        slug="test-provider-barber", name="Barber", name_fa="آرایشگر"
    )
    fallback_profession = Profession.objects.create(slug="test-provider-stylist", name="Stylist")
    inactive_profession = Profession.objects.create(
        slug="test-provider-retired", name="Retired profession", is_active=False
    )
    template.professions.add(profession)
    add_publishable_address(tenant, category)
    employee = account()
    employee_profile = provision(tenant, employee, Role.EMPLOYEE)
    employee_profile.professions.add(profession, fallback_profession, inactive_profession)
    employee_browser = public_session(employee)
    manager = account()
    manager_profile = provision(tenant, manager, Role.MANAGER)
    manager_browser = public_session(manager)
    recommendation = employee_browser.get("/api/v1/tenants/" + base + "me/templates/")
    assert recommendation.status_code == 200, recommendation.content
    assert [
        (row["slug"], row["category_match"], row["profession_match"])
        for row in recommendation.json()["results"]
    ] == [(template.slug, False, True)]
    first = add_offering(
        employee_browser, base, template.slug, buffer_after_minutes=5, is_active=True
    )
    second = add_offering(
        manager_browser,
        base,
        template.slug,
        price_tomans="30",
        duration_minutes=40,
        buffer_before_minutes=5,
        buffer_after_minutes=10,
        is_active=True,
    )
    assert first.status_code == second.status_code == 201, (first.content, second.content)
    one, two = first.json(), second.json()
    assert one["service_id"] == two["service_id"] and one["id"] != two["id"]
    assert one["price_tomans"] == "20" and two["price_tomans"] == "30"
    override_path = (
        base + f"providers/{employee_profile.pk}/offerings/{one['id']}/commercial-terms/"
    )
    assert_error(
        write(
            manager_browser,
            "patch",
            override_path,
            {"price_unit": "TOMAN", "price_tomans": "21"},
            etag=first["ETag"],
        ),
        403,
        "forbidden",
    )
    assert_error(
        write(owner, "patch", override_path, {"buffer_after_minutes": 0}, etag=first["ETag"]),
        400,
        "validation_error",
    )
    changed = write(
        owner,
        "patch",
        override_path,
        {"price_unit": "TOMAN", "price_tomans": "25", "duration_minutes": 35},
        etag=first["ETag"],
    )
    assert changed.status_code == 200, changed.content
    assert changed.json()["buffer_after_minutes"] == 5
    assert not employee_profile.is_provider_enabled
    assert Tenant.objects.get(pk=tenant.pk).revision == int(etag.strip('"'))
    event = TenantAuditEvent.objects.get(
        tenant=tenant, event_type="service_offering_owner_override"
    )
    assert str(event.target_id) == one["id"]
    assert event.actor_id == tenant.memberships.get(role=Role.OWNER).user_id
    assert event.metadata["provider_id"] == str(employee_profile.pk)
    assert event.metadata["changes"] == {
        "price_tomans": {"previous": "20", "current": "25", "price_unit": "TOMAN"},
        "duration_minutes": {"previous": 30, "current": 35},
    }
    assert StaffService.objects.get(pk=two["id"]).price_tomans == 30
    noop = write(
        owner,
        "patch",
        override_path,
        {"price_unit": "TOMAN", "price_tomans": "25"},
        etag=changed["ETag"],
    )
    assert noop["ETag"] == changed["ETag"]
    assert TenantAuditEvent.objects.filter(tenant=tenant, event_type=event.event_type).count() == 1
    assert_error(
        write(owner, "patch", override_path, {"duration_minutes": 38}, etag=first["ETag"]),
        412,
        "stale_revision",
    )
    assert_error(
        write(owner, "patch", override_path, {"duration_minutes": 38}), 428, "revision_required"
    )
    portal = f"/api/v1/tenants/public/{tenant.pk}/"
    anonymous = Client()
    assert anonymous.get(portal + "providers/").json()["results"] == []

    for profile in (employee_profile, manager_profile):
        response = write(
            owner,
            "put",
            f"{tenant.pk}/members/{profile.pk}/provider-eligibility/",
            {"enabled": True},
        )
        assert response.status_code == 200, response.content
    with CaptureQueriesContext(connection) as queries:
        rows = list(public_provider_list(tenant.pk))
        assert all(isinstance(row.public_professions, list) for row in rows)
    assert len(queries) == 2
    for lang, barber_name in (("en", "Barber"), ("fa", "آرایشگر")):
        response = anonymous.get(portal + f"providers/?lang={lang}")
        assert response.status_code == 200, response.content
        providers = {row["id"]: row for row in response.json()["results"]}
        assert set(providers) == {str(employee_profile.pk), str(manager_profile.pk)}
        assert all(
            set(row) == {"id", "display_name", "biography", "professions"}
            for row in providers.values()
        )
        assert providers[str(employee_profile.pk)]["professions"] == [
            {"slug": profession.slug, "display_name": barber_name},
            {"slug": fallback_profession.slug, "display_name": "Stylist"},
        ]
        assert providers[str(manager_profile.pk)]["professions"] == []
        if lang == "fa":
            assert all("ارائه‌دهنده" in row["display_name"] for row in providers.values())
    employee_path = portal + f"providers/{employee_profile.pk}/services/"
    manager_path = portal + f"providers/{manager_profile.pk}/services/"
    emp = anonymous.get(employee_path + "?lang=fa").json()["results"][0]
    mgr = anonymous.get(manager_path).json()["results"][0]
    assert emp["name"] == template.name_fa and mgr["name"] == template.name
    assert (emp["price_tomans"], emp["duration_minutes"]) == ("25", 35)
    assert (mgr["price_tomans"], mgr["duration_minutes"]) == ("30", 40)
    assert "buffer_after_minutes" not in emp and "bookable" not in emp
    assert anonymous.get(portal).json()["profession_slugs"] == [
        profession.slug,
        fallback_profession.slug,
    ]
    User.objects.filter(pk=employee.pk).update(is_active=False)
    assert_error(anonymous.get(employee_path), 404, "not_found")
    assert anonymous.get(portal).json()["profession_slugs"] == []


def test_replay_retains_identity_after_mutations_and_requires_current_access(workspace, template):
    owner, tenant, base, etag = workspace
    key = uuid4()
    original = add_offering(owner, base, template.slug, key=key)
    assert original.status_code == 201, original.content
    offering = base + f"me/offerings/{original.json()['id']}/"
    changed = write(
        owner,
        "patch",
        offering,
        {"price_unit": "TOMAN", "price_tomans": "22", "name": "My version"},
        etag=original["ETag"],
    )
    assert changed.status_code == 200, changed.content
    active = write(
        owner, "put", offering + "activation/", {"is_active": True}, etag=changed["ETag"]
    )
    inactive = write(
        owner, "put", offering + "activation/", {"is_active": False}, etag=active["ETag"]
    )
    assert inactive.status_code == 200, inactive.content
    template.is_active = False
    template.name = "Renamed global haircut"
    template.save(update_fields=["is_active", "name"])
    replay = add_offering(owner, base, template.slug, key=key)
    assert replay.status_code == 200 and replay.json() == inactive.json()
    assert replay.json()["base_text"]["name"] == "Test provider haircut"
    assert replay.json()["name"] == "My version"
    assert_error(
        add_offering(owner, base, template.slug, price_tomans="22", key=key),
        409,
        "idempotency_conflict",
    )
    assert_error(add_offering(owner, base, template.slug), 409, "template_unavailable")
    assert_error(
        add_offering(Client(), base, template.slug, key=key), 403, "authentication_required"
    )
    custom_key = uuid4()
    new = add_offering(owner, base, price_tomans="0", key=custom_key)
    assert new.status_code == 201, new.content
    replay_custom = add_offering(owner, base, price_tomans="0", key=custom_key)
    assert replay_custom.status_code == 200 and replay_custom.json()["id"] == new.json()["id"]
    assert Service.objects.filter(tenant=tenant, kind=ServiceKind.CUSTOM).count() == 1
    Tenant.objects.filter(pk=tenant.pk).update(status="ARCHIVED")
    assert_error(
        add_offering(owner, base, price_tomans="0", key=custom_key), 409, "invalid_transition"
    )


def test_post_acceptance_offering_and_cross_tenant_authorization(workspace, settings):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    owner, tenant, base, etag = workspace
    item = write(owner, "put", f"{tenant.pk}/mode/", {"mode": "TEAM"}, etag=etag)
    assert item.status_code == 200, item.content
    tenant.refresh_from_db()
    category = BusinessCategory.objects.create(slug="test-accepted-provider", name="Test category")
    add_publishable_address(tenant, category)
    phone = "+989120000124"
    employee = public_session(account(phone))
    invited = invite(owner, tenant.pk, phone, Role.EMPLOYEE)
    assert invited.status_code == 201, invited.content
    invitation_id = invited.json()[0]["id"]
    assert_error(add_offering(employee, base), 404, "not_found")
    assert accept(employee, invitation_id).status_code == 200
    result = add_offering(employee, base)
    assert result.status_code == 201, result.content
    outsider = public_session(account())
    own, _ = draft(outsider)
    other_base = own["id"] + "/catalog/"
    assert_error(outsider.get("/api/v1/tenants/" + base + "providers/offerings/"), 404, "not_found")
    path = (
        other_base
        + f"providers/{result.json()['provider_id']}/offerings/{result.json()['id']}/commercial-terms/"
    )
    assert_error(
        write(
            outsider,
            "patch",
            path,
            {"price_unit": "TOMAN", "price_tomans": "21"},
            etag=result["ETag"],
        ),
        404,
        "not_found",
    )


@pytest.mark.parametrize(
    ("mode", "role"),
    [("SOLO", Role.OWNER), ("TEAM", Role.OWNER), ("TEAM", Role.MANAGER), ("TEAM", Role.EMPLOYEE)],
)
def test_member_manages_custom_offering_without_template_or_provider_eligibility(
    workspace, mode, role
):
    owner, tenant, base, etag = workspace
    mode_result = write(owner, "put", f"{tenant.pk}/mode/", {"mode": mode}, etag=etag)
    assert mode_result.status_code == 200, mode_result.content
    if role == Role.OWNER:
        browser = owner
    else:
        user = account()
        provision(tenant, user, role)
        browser = public_session(user)

    path = f"/api/v1/tenants/{base}me/offerings/"
    assert browser.get(path).json()["results"] == []
    created = add_offering(browser, base, name="Manual beard trim", duration_minutes=15)
    assert created.status_code == 201, created.content
    row = created.json()
    assert row["template_slug"] is None and not row["is_active"]
    assert not StaffProfile.objects.get(pk=row["provider_id"]).is_provider_enabled
    detail = base + f"me/offerings/{row['id']}/"
    assert browser.get("/api/v1/tenants/" + detail).json()["name"] == "Manual beard trim"
    edits = {
        "name": "Manual beard styling",
        "description": "Trim and finish",
        "price_unit": "TOMAN",
        "price_tomans": "25",
        "duration_minutes": 25,
        "buffer_before_minutes": 5,
        "buffer_after_minutes": 5,
    }
    current = write(browser, "patch", detail, edits, etag=created["ETag"])
    assert current.status_code == 200, current.content
    assert {field: current.json()[field] for field in edits} == edits
    for active in (True, False, True):
        current = write(
            browser, "put", detail + "activation/", {"is_active": active}, etag=current["ETag"]
        )
        assert current.status_code == 200, current.content
        results = browser.get(path + f"?is_active={str(active).lower()}").json()["results"]
        assert [(item["id"], item["is_active"]) for item in results] == [(row["id"], active)]
    assert Service.objects.get(pk=row["service_id"]).template_id is None


def test_postgresql_constraints_defend_direct_writes(workspace, template):
    owner, tenant, base, etag = workspace

    def rejects(name, action):
        with pytest.raises(IntegrityError) as error, transaction.atomic():
            action()
        assert error.value.__cause__.diag.constraint_name == name

    first = add_offering(owner, base)
    assert first.status_code == 201, first.content
    row = StaffService.objects.get(pk=first.json()["id"])
    own_employee = provision(tenant, account(), Role.EMPLOYEE)
    other_tenant = Tenant.objects.create()
    provision(other_tenant, account(), Role.OWNER)
    foreign = provision(other_tenant, account(), Role.EMPLOYEE)
    another_service = Service.objects.create(
        tenant=other_tenant, kind=ServiceKind.CUSTOM, name="Other"
    )
    rejects(
        "offering_member_tenant_fk",
        lambda: StaffService.objects.filter(pk=row.pk).update(staff_profile=foreign),
    )
    rejects(
        "offering_service_tenant_kind_fk",
        lambda: StaffService.objects.filter(pk=row.pk).update(service=another_service),
    )
    rejects(
        "offering_service_tenant_kind_fk",
        lambda: StaffService.objects.filter(pk=row.pk).update(definition_kind=ServiceKind.TEMPLATE),
    )
    rejects(
        "offering_custom_once",
        lambda: StaffService.objects.create(
            tenant=tenant,
            service=row.service,
            definition_kind=row.definition_kind,
            price_tomans=1,
            duration_minutes=1,
            staff_profile=own_employee,
            creation_key=uuid4(),
            creation_fingerprint="a" * 64,
        ),
    )
    for bounds in (
        {"price_tomans": 10**9},
        {"duration_minutes": 0},
        {"duration_minutes": 721},
        {"revision": 0},
        {"buffer_before_minutes": 181},
        {"buffer_after_minutes": 181},
    ):
        rejects(
            "offering_commercial_bounds_ck",
            lambda bounds=bounds: StaffService.objects.filter(pk=row.pk).update(**bounds),
        )
    with pytest.raises(ProtectedError):
        row.service.delete()
    with pytest.raises(ProtectedError):
        row.staff_profile.delete()
    second = add_offering(owner, base, template.slug)
    assert second.status_code == 201, second.content
    shared = StaffService.objects.get(pk=second.json()["id"])
    rejects(
        "service_template_once",
        lambda: Service.objects.create(
            tenant=tenant, template=template, kind=ServiceKind.TEMPLATE, name="Duplicate"
        ),
    )
    rejects(
        "offering_staff_service_once",
        lambda: StaffService.objects.create(
            tenant=tenant,
            service=shared.service,
            definition_kind=ServiceKind.TEMPLATE,
            price_tomans=1,
            duration_minutes=1,
            staff_profile=shared.staff_profile,
            creation_key=uuid4(),
            creation_fingerprint="b" * 64,
        ),
    )
    with pytest.raises(ProtectedError):
        template.delete()
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT conname, convalidated, condeferrable
            FROM pg_constraint WHERE conrelid = 'catalog_staffservice'::regclass
            AND conname IN ('offering_member_tenant_fk', 'offering_service_tenant_kind_fk')
            ORDER BY conname
        """)
        assert cursor.fetchall() == [
            ("offering_member_tenant_fk", True, False),
            ("offering_service_tenant_kind_fk", True, False),
        ]


def test_accounts_projection_matches_existing_eligibility():
    users = [account(), account(), account()]
    users[1].is_active = False
    users[1].save(update_fields=["is_active"])
    users[2].email_verified_at = None
    users[2].save(update_fields=["email_verified_at"])
    users.append(
        User.objects.create_user(
            email=f"{uuid4().hex}@example.invalid", password="Example-password-395!"
        )
    )
    assert set(
        public_users().filter(pk__in=[user.pk for user in users]).values_list("pk", flat=True)
    ) == {user.pk for user in users if public_user(user)}


def test_owner_terms_and_operator_inspection_are_scoped(workspace, template):
    owner, tenant, base, etag = workspace
    people = [account() for _ in range(3)]
    first_manager = provision(tenant, people[0], Role.MANAGER)
    second_manager = provision(tenant, people[1], Role.MANAGER)
    employee = provision(tenant, people[2], Role.EMPLOYEE)
    manager_browser, peer_browser, employee_browser = [public_session(user) for user in people]
    manager = add_offering(manager_browser, base, template.slug, buffer_before_minutes=7)
    peer = add_offering(peer_browser, base, template.slug)
    employee_offering = add_offering(employee_browser, base, template.slug)
    assert [r.status_code for r in (manager, peer, employee_offering)] == [201] * 3
    listing = "/api/v1/tenants/" + base + "providers/offerings/"
    assert {row["provider_id"] for row in manager_browser.get(listing).json()["results"]} == {
        str(first_manager.pk),
        str(employee.pk),
    }
    assert_error(
        manager_browser.get(listing + f"?provider_id={second_manager.pk}"), 404, "not_found"
    )
    assert_error(employee_browser.get(listing), 403, "forbidden")

    item_id = manager.json()["id"]
    change = write(
        owner,
        "patch",
        base + f"providers/{first_manager.pk}/offerings/{item_id}/commercial-terms/",
        {"price_unit": "TOMAN", "price_tomans": "0", "duration_minutes": 60},
        etag=manager["ETag"],
    )
    assert change.status_code == 200, change.content
    data = change.json()
    assert data["price_tomans"] == "0" and data["duration_minutes"] == 60
    assert data["buffer_before_minutes"] == 7 and not data["is_active"]
    scoped = base + f"me/offerings/{peer.json()['id']}/"
    assert_error(
        write(manager_browser, "patch", scoped, {"duration_minutes": 20}, etag=peer["ETag"]),
        404,
        "not_found",
    )

    browser = Client(enforce_csrf_checks=True)
    browser.cookies = manager_browser.cookies.copy()
    assert_error(
        write(
            browser,
            "patch",
            base + f"me/offerings/{item_id}/",
            {"duration_minutes": 15},
            etag=change["ETag"],
        ),
        403,
        "csrf_failed",
    )


def test_audit_failure_rolls_back_definition_and_offering_changes(workspace, monkeypatch):
    from apps.catalog import offerings
    from django.db import DatabaseError

    owner, tenant, base, etag = workspace
    created = add_offering(owner, base)
    assert created.status_code == 201, created.content

    def fail_audit(*args, **kwargs):
        raise DatabaseError("Test audit persistence failure")

    monkeypatch.setattr(offerings, "audit", fail_audit)
    path = base + f"me/offerings/{created.json()['id']}/"
    rejected = write(
        owner,
        "patch",
        path,
        {"name": "Other name", "price_unit": "TOMAN", "price_tomans": "50"},
        etag=created["ETag"],
    )
    assert_error(rejected, 503, "tenant_unavailable")
    row = StaffService.objects.get(pk=created.json()["id"])
    assert row.price_tomans == 20 and row.service.name == "Special cut" and row.revision == 1
    assert (
        TenantAuditEvent.objects.filter(
            tenant=tenant, event_type="service_offering_updated"
        ).count()
        == 0
    )


def test_same_account_keeps_distinct_offerings_across_tenants(workspace, template):
    owner, tenant, base, etag = workspace
    member = account()
    provision(tenant, member, Role.EMPLOYEE)
    browser = public_session(member)
    first = add_offering(browser, base, template.slug, price_tomans="12")
    new_team, second_etag = draft(owner)
    other_tenant = Tenant.objects.get(pk=new_team["id"])
    provision(other_tenant, member, Role.MANAGER)
    other_base = f"{other_tenant.pk}/catalog/"
    second = add_offering(
        browser, other_base, template.slug, price_tomans="2500", duration_minutes=51
    )
    assert first.status_code == second.status_code == 201, (first.content, second.content)
    first_row, second_row = first.json(), second.json()
    assert first_row["service_id"] != second_row["service_id"]
    assert first_row["provider_id"] != second_row["provider_id"]
    assert (first_row["price_unit"], first_row["price_tomans"]) == ("TOMAN", "12")
    assert (second_row["price_unit"], second_row["price_tomans"]) == ("TOMAN", "2500")
    assert_error(
        write(
            browser,
            "patch",
            other_base + f"me/offerings/{first_row['id']}/",
            {"duration_minutes": 22},
            etag=first["ETag"],
        ),
        404,
        "not_found",
    )


def test_legacy_price_is_only_accepted_for_exact_completed_create_replay(workspace):
    import hashlib
    import json

    from apps.catalog.api.offering_serializers import LegacyCustomReplay

    owner, tenant, base, _ = workspace
    key = uuid4()
    request = {
        "currency": "IRR",
        "price_amount": "750000.00",
        "duration_minutes": 30,
        "name": "Special cut",
    }
    old = LegacyCustomReplay(data=request)
    assert old.is_valid(), old.errors
    new = add_offering(owner, base, price_tomans="75000", key=key)
    assert new.status_code == 201
    fingerprint = hashlib.sha256(
        json.dumps(
            [ServiceKind.CUSTOM, old.validated_data], sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()
    StaffService.objects.filter(pk=new.json()["id"]).update(creation_fingerprint=fingerprint)
    path = base + "me/offerings/custom/"
    replay = write(owner, "post", path, request, key=key)
    assert replay.status_code == 200, replay.content
    assert replay.json()["id"] == new.json()["id"]
    assert replay.json()["price_tomans"] == "75000"
    assert replay.json()["price_unit"] == "TOMAN"
    assert_error(write(owner, "post", path, request, key=uuid4()), 400, "invalid_price_unit")
    assert_error(
        write(owner, "post", path, {**request, "price_amount": "760000"}, key=key),
        409,
        "idempotency_conflict",
    )
    stale = write(
        owner,
        "patch",
        base + f"me/offerings/{new.json()['id']}/",
        {"price_amount": "760000"},
        etag=new["ETag"],
    )
    assert stale.status_code == 400
    assert StaffService.objects.get(tenant=tenant).price_tomans == 75000
