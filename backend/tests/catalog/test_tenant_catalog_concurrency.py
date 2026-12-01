from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.catalog.models import Service, ServiceTemplate, StaffService
from apps.tenants.models import Membership, Role, StaffProfile, Tenant, TenantAuditEvent
from django.contrib.sessions.models import Session
from django.db import connection, connections, transaction
from test_tenant_catalog_postgresql import add_offering, provision
from tests.tenants.test_tenants_postgresql import account, public_session, write


@pytest.fixture
def committed_workspace(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        suffix = uuid4().hex
        with transaction.atomic():
            tenant = Tenant.objects.create()
            people = [account() for _ in range(3)]
            owner = provision(tenant, people[0], Role.OWNER)
            employee = provision(tenant, people[1], Role.EMPLOYEE)
            manager = provision(tenant, people[2], Role.MANAGER)
            template = ServiceTemplate.objects.create(
                slug=f"concurrent-{suffix}", name=f"Concurrent {suffix}"
            )
        browsers = [public_session(person) for person in [*people, people[1]]]
        sessions = [browser.session.session_key for browser in browsers]
        try:
            yield tenant, template, (owner, employee, manager), browsers
        finally:
            with transaction.atomic():
                StaffService.objects.filter(tenant=tenant).delete()
                Service.objects.filter(tenant=tenant).delete()
                TenantAuditEvent.objects.filter(tenant=tenant).delete()
                StaffProfile.objects.filter(membership__tenant=tenant).delete()
                Membership.objects.filter(tenant=tenant).delete()
                tenant.delete()
                template.delete()
                Session.objects.filter(pk__in=sessions).delete()
                User.objects.filter(pk__in=[person.pk for person in people]).delete()


def race(*work):
    barrier = Barrier(len(work), timeout=8)

    def run(callback):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '8s'")
                cursor.execute("SET statement_timeout = '12s'")
            barrier.wait()
            return callback()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(work)) as executor:
        jobs = [executor.submit(run, func) for func in work]
        return [job.result(timeout=20) for job in jobs]


@pytest.mark.postgresql
def test_shared_identity_duplicate_replay_and_stale_override(committed_workspace):
    (
        tenant,
        template,
        (_, employee, _),
        (owner_browser, employee_browser, manager_browser, second_employee_browser),
    ) = committed_workspace
    base = f"{tenant.pk}/catalog/"
    responses = race(
        lambda: add_offering(employee_browser, base, template.slug),
        lambda: add_offering(manager_browser, base, template.slug, price_tomans="40"),
    )
    assert [r.status_code for r in responses] == [201, 201], [r.content for r in responses]
    assert Service.objects.filter(tenant=tenant, template=template).count() == 1
    assert StaffService.objects.filter(tenant=tenant, service__template=template).count() == 2
    key = uuid4()
    retries = race(
        lambda: add_offering(employee_browser, base, key=key),
        lambda: add_offering(second_employee_browser, base, key=key),
    )
    assert sorted(r.status_code for r in retries) == [200, 201]
    assert retries[0].json()["id"] == retries[1].json()["id"]
    selected = responses[0]
    offering_id = selected.json()["id"]
    changed = race(
        lambda: write(
            employee_browser,
            "patch",
            base + f"me/offerings/{offering_id}/",
            {"price_unit": "TOMAN", "price_tomans": "29"},
            etag=selected["ETag"],
        ),
        lambda: write(
            owner_browser,
            "patch",
            base + f"providers/{employee.pk}/offerings/{offering_id}/commercial-terms/",
            {"price_unit": "TOMAN", "price_tomans": "31"},
            etag=selected["ETag"],
        ),
    )
    assert sorted(r.status_code for r in changed) == [200, 412]
    assert StaffService.objects.get(pk=offering_id).revision == 2
    assert (
        TenantAuditEvent.objects.filter(
            tenant=tenant,
            target_id=offering_id,
            event_type__in=(
                "service_offering_updated",
                "service_offering_owner_override",
            ),
        ).count()
        == 1
    )


@pytest.mark.postgresql
def test_membership_removal_and_own_mutation_serialize(committed_workspace):
    tenant, _, (_, employee, _), (owner_browser, employee_browser, _, _) = committed_workspace
    base = f"{tenant.pk}/catalog/"
    item = add_offering(employee_browser, base)
    assert item.status_code == 201, item.content
    removed, changed = race(
        lambda: write(owner_browser, "post", f"{tenant.pk}/members/{employee.pk}/deactivate/"),
        lambda: write(
            employee_browser,
            "patch",
            base + f"me/offerings/{item.json()['id']}/",
            {"duration_minutes": 45},
            etag=item["ETag"],
        ),
    )
    assert removed.status_code == 200, removed.content
    assert changed.status_code in (200, 404), changed.content
    offering = StaffService.objects.get(pk=item.json()["id"])
    assert offering.duration_minutes == (45 if changed.status_code == 200 else 30)
    assert Membership.objects.get(pk=employee.pk).status == "INACTIVE"


@pytest.mark.postgresql
def test_template_retirement_and_first_selection_serialize(committed_workspace):
    tenant, template, _, (_, browser, _, _) = committed_workspace
    base = f"{tenant.pk}/catalog/"
    selected, retired = race(
        lambda: add_offering(browser, base, template.slug),
        lambda: ServiceTemplate.objects.filter(pk=template.pk).update(is_active=False),
    )
    assert retired == 1
    if selected.status_code == 201:
        assert StaffService.objects.filter(tenant=tenant, service__template=template).count() == 1
    else:
        assert (
            selected.status_code == 409
            and selected.json()["error"]["code"] == "template_unavailable"
        )
        assert not Service.objects.filter(tenant=tenant, template=template).exists()


@pytest.mark.postgresql
def test_archiving_and_provider_terms_serialize(committed_workspace):
    tenant, _, _, (owner_browser, browser, _, _) = committed_workspace
    base = f"{tenant.pk}/catalog/"
    item = add_offering(browser, base)
    assert item.status_code == 201, item.content
    archived, changed = race(
        lambda: write(owner_browser, "post", f"{tenant.pk}/archive/", etag='"1"'),
        lambda: write(
            browser,
            "patch",
            base + f"me/offerings/{item.json()['id']}/",
            {"duration_minutes": 45},
            etag=item["ETag"],
        ),
    )
    assert archived.status_code == 200, archived.content
    assert changed.status_code in (200, 409), changed.content
    assert StaffService.objects.get(pk=item.json()["id"]).duration_minutes == (
        45 if changed.status_code == 200 else 30
    )
    assert Tenant.objects.get(pk=tenant.pk).status == "ARCHIVED"


@pytest.mark.postgresql
def test_classification_change_and_activation_cannot_both_succeed(committed_workspace):
    from apps.catalog.models import BusinessCategory, Profession

    tenant, template, _, (owner, employee, _, _) = committed_workspace
    category = BusinessCategory.objects.create(slug="medical-dental", name="Medical and dental")
    profession = Profession.objects.create(
        slug="test-medical", name="Medical", medical_discipline="MEDICAL"
    )
    category.professions.add(profession)
    base = f"{tenant.pk}/catalog/"
    result = add_offering(employee, base, template.slug)
    assert result.status_code == 201
    try:
        changed, activated = race(
            lambda: write(
                owner,
                "patch",
                f"{tenant.pk}/profile/",
                {
                    "category_slug": category.slug,
                    "medical_business_type": "MEDICAL_PRACTICE",
                    "medical_specialty_slugs": [profession.slug],
                },
                etag='"1"',
            ),
            lambda: write(
                employee,
                "put",
                base + f"me/offerings/{result.json()['id']}/activation/",
                {"is_active": True},
                etag=result["ETag"],
            ),
        )
        assert sorted((changed.status_code, activated.status_code)) == [200, 409]
        tenant.refresh_from_db()
        current = StaffService.objects.get(pk=result.json()["id"])
        assert (tenant.category_id == category.pk) != current.is_active
    finally:
        tenant.medical_specialties.all().delete()
        Tenant.objects.filter(pk=tenant.pk).update(category=None, medical_business_type=None)
        category.delete()
        profession.delete()
