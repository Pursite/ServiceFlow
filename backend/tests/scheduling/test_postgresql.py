from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from apps.catalog.models import BusinessCategory, StaffService
from apps.scheduling import booking_boundary, engine, rate_limits, selectors
from apps.scheduling.models import DateOverrideInterval, SchedulingPolicy, TimeBlock, WeeklyInterval
from apps.tenants.models import Role, Tenant, TenantAuditEvent
from apps.tenants.services import TenantError
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client
from django.test.utils import CaptureQueriesContext
from psycopg.types.range import Range
from tests.catalog.test_tenant_catalog_postgresql import (
    add_offering,
    add_publishable_address,
    provision,
)
from tests.tenants.test_tenants_postgresql import API, account, draft, public_session, write

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]
NOW = datetime(2031, 12, 1, 4, tzinfo=UTC)
TODAY = date(2031, 12, 1)


def failed(response, status, code):
    assert response.status_code == status, response.content
    assert response.json()["error"]["code"] == code


@pytest.fixture
def workspace(monkeypatch):
    monkeypatch.setattr(rate_limits, "require_budget", lambda *_: None)
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    monkeypatch.setattr("apps.bookings.services.now_db", lambda: NOW)
    actor = account()
    browser = public_session(actor)
    record, _ = draft(browser)
    tenant = Tenant.objects.get(pk=record["id"])
    profile = tenant.memberships.get(user=actor).staff
    return browser, tenant, profile, f"{tenant.pk}/scheduling/me/"


def week(*entries):
    return {
        "intervals": [
            dict(weekday=day, kind=kind, start=start, end=end) for day, kind, start, end in entries
        ]
    }


def test_private_self_setup_revisions_and_audit(workspace):
    owner, tenant, profile, path = workspace
    assert owner.get(API + path + "policy/").headers["ETag"] == '"0"'
    assert not profile.is_provider_enabled
    mutation = week((TODAY.weekday(), "WORK", "09:00", "24:00"))
    failed(write(owner, "put", path + "weekly/", mutation), 428, "revision_required")
    result = write(owner, "put", path + "weekly/", mutation, etag='"0"')
    assert result.status_code == 200, result.json()
    assert result.json() == {**mutation, "revision": "1"}
    failed(write(owner, "put", path + "weekly/", mutation, etag='"0"'), 412, "stale_revision")
    result = write(owner, "put", path + "weekly/", mutation, etag='"1"')
    assert result.headers["ETag"] == '"1"'
    assert (
        TenantAuditEvent.objects.filter(
            tenant=tenant, event_type="scheduling_configuration_changed"
        ).count()
        == 1
    )
    audit = owner.get(API + f"{tenant.pk}/audit/").json()
    assert "scheduling_configuration_changed" not in str(audit)
    failed(public_session(account()).get(API + path + "weekly/"), 404, "not_found")
    assert Client().get(API + path + "weekly/").status_code == 403


@pytest.mark.parametrize("role", [Role.MANAGER, Role.EMPLOYEE])
def test_member_calendars_stay_independent_in_team(workspace, role):
    owner, tenant, profile, path = workspace
    tenant.mode = "TEAM"
    tenant.save(update_fields=["mode"])
    member = account()
    own = provision(tenant, member, role)
    browser = public_session(member)
    response = write(
        browser, "put", path + "weekly/", week((2, "WORK", "11:00", "12:00")), etag='"0"'
    )
    assert response.status_code == 200
    assert owner.get(API + path + "weekly/").json()["intervals"] == []
    assert WeeklyInterval.objects.get(policy_id=own.pk).minutes == Range(660, 720)
    assert not SchedulingPolicy.objects.filter(pk=profile.pk).exists()
    response = write(
        owner, "put", path + "weekly/", {"provider_id": str(own.pk), "intervals": []}, etag='"0"'
    )
    failed(response, 400, "validation_error")


def test_policy_mode_transitions_and_expired_window(workspace, monkeypatch):
    browser, _, profile, path = workspace
    policy = {
        "mode": "FIXED",
        "minimum_notice_minutes": 60,
        "fixed_start_date": TODAY.isoformat(),
        "fixed_end_date": (TODAY + engine.DAY).isoformat(),
        "slot_increment_minutes": 5,
        "appointment_gap_minutes": 10,
    }
    result = write(browser, "put", path + "policy/", policy, etag='"0"')
    assert result.status_code == 200, result.json()
    assert result.json()["rolling_days"] is None
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW + 3 * engine.DAY)
    monkeypatch.setattr("apps.bookings.services.now_db", lambda: NOW + 3 * engine.DAY)
    browser = public_session(profile.membership.user)
    result = write(
        browser, "put", path + "policy/", policy | {"appointment_gap_minutes": 0}, etag='"1"'
    )
    assert result.status_code == 200
    result = write(
        browser, "put", path + "policy/", policy | {"fixed_end_date": TODAY.isoformat()}, etag='"2"'
    )
    failed(result, 400, "validation_error")
    rolling = {
        "mode": "ROLLING",
        "rolling_days": 14,
        "minimum_notice_minutes": 0,
        "slot_increment_minutes": 30,
        "appointment_gap_minutes": 0,
    }
    result = write(browser, "put", path + "policy/", rolling, etag='"2"')
    assert result.status_code == 200 and result.json()["fixed_end_date"] is None


def test_override_and_block_contract_with_localized_errors(workspace):
    browser, _, _, path = workspace
    override = f"{path}overrides/{TODAY}/"
    result = write(
        browser, "put", override, {"intervals": [{"start": "00:00", "end": "24:00"}]}, etag='"0"'
    )
    assert result.status_code == 200, result.json()
    stop = TODAY + engine.DAY
    result = browser.get(API + f"{path}overrides/?from={TODAY}&to={stop}")
    assert result.json()["overrides"][0]["intervals"] == [{"start": "00:00", "end": "24:00"}]
    key = uuid4()
    block = {"starts_at": f"{TODAY}T23:00+03:30", "ends_at": f"{stop}T00:00+03:30"}
    result = write(browser, "put", f"{path}blocks/{key}/", block, etag='"1"')
    assert result.status_code == 201, result.json()
    assert result.json()["starts_at"] == f"{TODAY}T19:30:00Z"
    assert browser.get(API + f"{path}blocks/?from={TODAY}&to={stop}").json()["blocks"][0][
        "key"
    ] == str(key)
    result = write(browser, "put", f"{path}blocks/{uuid4()}/", block, etag='"2"')
    failed(result, 409, "schedule_interval_conflict")
    assert write(browser, "delete", f"{path}blocks/{key}/", etag='"2"').headers["ETag"] == '"3"'
    assert write(browser, "delete", f"{path}blocks/{key}/", etag='"3"').headers["ETag"] == '"3"'
    fa = browser.put(
        API + override,
        {"intervals": [{"start": "24:00", "end": "24:00"}]},
        content_type="application/json",
        HTTP_IF_MATCH='"3"',
        HTTP_ACCEPT_LANGUAGE="fa",
    )
    failed(fa, 400, "validation_error")
    assert fa.json()["error"]["fields"]["intervals.0.start"][0]["code"] == "invalid_schedule_time"
    en = browser.put(
        API + override,
        {"intervals": [{"start": "24:00", "end": "24:00"}]},
        content_type="application/json",
        HTTP_IF_MATCH='"3"',
        HTTP_ACCEPT_LANGUAGE="en",
    )
    assert (
        fa.json()["error"]["fields"]["intervals.0.start"][0]["message"]
        != en.json()["error"]["fields"]["intervals.0.start"][0]["message"]
    )


def test_availability_eligibility_budget_scoping_and_bounded_reads(workspace, monkeypatch):
    browser, tenant, profile, path = workspace
    category = BusinessCategory.objects.create(slug="schedule-test-category", name="Test category")
    add_publishable_address(tenant, category)
    profile.is_provider_enabled = True
    profile.save(update_fields=["is_provider_enabled"])
    terms = add_offering(
        browser, f"{tenant.pk}/catalog/", is_active=True, buffer_after_minutes=5
    ).json()
    endpoint = f"{tenant.pk}/providers/{profile.pk}/availability/"
    request = {
        "from": str(TODAY),
        "to": str(TODAY + engine.DAY),
        "offerings": [
            {"id": terms["id"], "configuration_revision": terms["configuration_revision"]},
        ],
    }
    customer = public_session(account())
    assert write(customer, "post", endpoint, request).json()["starts_at"] == []
    assert (
        write(
            browser,
            "put",
            path + "weekly/",
            week((TODAY.weekday(), "WORK", "09:00", "10:00")),
            etag='"0"',
        ).status_code
        == 200
    )
    with CaptureQueriesContext(connection) as short:
        result = write(customer, "post", endpoint, request)
    assert result.status_code == 200, result.json()
    assert result.json()["starts_at"] == [f"{TODAY}T05:30:00Z", f"{TODAY}T05:45:00Z"]
    assert result.headers["Cache-Control"] == "no-store"
    with CaptureQueriesContext(connection) as long:
        assert (
            write(
                customer, "post", endpoint, request | {"to": str(TODAY + 7 * engine.DAY)}
            ).status_code
            == 200
        )
    assert len(short) == len(long)
    failed(
        write(customer, "post", endpoint, request | {"to": str(TODAY + 8 * engine.DAY)}),
        400,
        "validation_error",
    )
    failed(
        write(
            customer,
            "post",
            endpoint,
            request | {"offerings": [{"id": str(uuid4()), "configuration_revision": "1"}]},
        ),
        404,
        "not_found",
    )
    failed(
        write(
            customer,
            "post",
            endpoint,
            request | {"offerings": [{**request["offerings"][0], "configuration_revision": "20"}]},
        ),
        409,
        "offering_terms_changed",
    )
    monkeypatch.setattr(
        booking_boundary,
        "classify_starts",
        lambda *args, **_kwargs: [
            {
                "starts_at": start,
                "state": "HELD"
                if start == engine.midnight(TODAY) + timedelta(hours=9)
                else "AVAILABLE",
            }
            for start in args[4]
        ],
    )
    assert write(customer, "post", endpoint, request).json()["starts_at"] == [f"{TODAY}T05:45:00Z"]
    StaffService.objects.filter(pk=terms["id"]).update(is_active=False)
    failed(write(customer, "post", endpoint, request), 404, "not_found")
    StaffService.objects.filter(pk=terms["id"]).update(is_active=True)
    profile.is_provider_enabled = False
    profile.save(update_fields=["is_provider_enabled"])
    failed(write(customer, "post", endpoint, request), 404, "not_found")
    profile.is_provider_enabled = True
    profile.save(update_fields=["is_provider_enabled"])
    tenant.status = "DRAFT"
    tenant.save(update_fields=["status"])
    failed(write(customer, "post", endpoint, request), 404, "not_found")


def test_every_authorized_attempt_is_charged_before_parsing(workspace, monkeypatch):
    browser, tenant, profile, path = workspace
    calls = []
    monkeypatch.setattr(rate_limits, "require_budget", lambda _, operation: calls.append(operation))
    assert (
        browser.put(API + path + "weekly/", "bad json", content_type="application/json").status_code
        == 400
    )
    assert write(browser, "put", path + "weekly/", {"intervals": []}, etag='"0"').status_code == 200
    response = write(
        browser, "post", f"{tenant.pk}/providers/{profile.pk}/availability/", {"bad": True}
    )
    assert response.status_code == 400
    assert calls == ["mutation", "mutation", "availability"]


@pytest.mark.parametrize(
    "value", [Range(empty=True), Range(None, 30), Range(0, None), Range(-1, 30), Range(0, 1441)]
)
def test_postgres_rejects_empty_unbounded_and_outside_minute_ranges(workspace, value):
    _, _, profile, _ = workspace
    policy = SchedulingPolicy.objects.create(staff_profile=profile)
    for model, kwargs in [
        (WeeklyInterval, {"weekday": 0, "kind": "WORK"}),
        (DateOverrideInterval, {"date": TODAY}),
    ]:
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.create(policy=policy, minutes=value, **kwargs)


@pytest.mark.parametrize(
    "literal",
    [
        "empty",
        "(,2031-12-01 09:00+00)",
        "[2031-12-01 09:00+00,)",
        "[-infinity,2031-12-01 09:00+00)",
        "[2031-12-01 09:00+00,infinity)",
        "(2031-12-01 09:00+00,2031-12-01 10:00+00]",
        "[2031-12-01 09:00+00,2032-04-01 09:00+00)",
    ],
)
def test_postgres_rejects_invalid_timestamp_ranges(workspace, literal):
    _, _, profile, _ = workspace
    policy = SchedulingPolicy.objects.create(staff_profile=profile)
    with (
        pytest.raises(IntegrityError, match="scheduling_block_bounds_ck"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "INSERT INTO scheduling_timeblock (policy_id, key, timespan) VALUES (%s, %s, %s::tstzrange)",
            [policy.pk, uuid4(), literal],
        )


def test_postgres_allows_adjacency_and_last_minute_but_rejects_overlap(workspace):
    _, _, profile, _ = workspace
    policy = SchedulingPolicy.objects.create(staff_profile=profile)
    with pytest.raises(ProtectedError):
        profile.delete()
    for model, kwargs in [
        (WeeklyInterval, {"weekday": 0, "kind": "WORK"}),
        (DateOverrideInterval, {"date": TODAY}),
    ]:
        for start, end in [(0, 1439), (1439, 1440)]:
            model.objects.create(policy=policy, minutes=Range(start, end), **kwargs)
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.create(policy=policy, minutes=Range(1438, 1440), **kwargs)
    edge = engine.midnight(TODAY + engine.DAY)
    for start, end in [(edge - engine.MINUTE, edge), (edge, edge + engine.MINUTE)]:
        TimeBlock.objects.create(policy=policy, key=uuid4(), timespan=Range(start, end))
    with pytest.raises(IntegrityError), transaction.atomic():
        TimeBlock.objects.create(
            policy=policy, key=uuid4(), timespan=Range(edge - engine.MINUTE, edge + engine.MINUTE)
        )


def test_calendar_edits_check_proposed_capacity_before_any_write(workspace, monkeypatch):
    browser, tenant, profile, path = workspace
    full = week((TODAY.weekday(), "WORK", "09:00", "18:00"))
    assert write(browser, "put", path + "weekly/", full, etag='"0"').status_code == 200

    def reject(tenant_id, profile_id, *, before, after, as_of):
        assert (tenant_id, profile_id, as_of) == (tenant.pk, profile.pk, NOW)
        assert before(TODAY, TODAY)
        assert after(TODAY, TODAY) == []
        raise TenantError("schedule_has_active_bookings", 409)

    monkeypatch.setattr(booking_boundary, "protect_capacity", reject)
    failed(
        write(browser, "put", path + "weekly/", {"intervals": []}, etag='"1"'),
        409,
        "schedule_has_active_bookings",
    )
    assert selectors.current_policy(profile.pk).revision == 1
    assert browser.get(API + path + "weekly/").json()["intervals"] == full["intervals"]


def test_installed_booking_gate_fails_closed(workspace, monkeypatch):
    browser, _, _, path = workspace
    from django.db import DatabaseError

    def unavailable(*_args, **_kwargs):
        raise DatabaseError

    monkeypatch.setattr("apps.bookings.occupancy.provider_obligations", unavailable)
    failed(
        write(browser, "put", path + "weekly/", week((0, "WORK", "09:00", "18:00")), etag='"0"'),
        503,
        "schedule_booking_check_unavailable",
    )


def test_calendar_is_tenant_scoped_for_the_same_global_user(workspace):
    browser, tenant, profile, path = workspace
    second = Tenant.objects.create(name="Second scheduling workspace")
    other = provision(second, profile.membership.user, Role.OWNER)
    first = week((1, "WORK", "09:00", "10:00"))
    assert write(browser, "put", path + "weekly/", first, etag='"0"').status_code == 200
    other_path = f"{second.pk}/scheduling/me/weekly/"
    assert browser.get(API + other_path).json() == {"intervals": [], "revision": "0"}
    assert (
        write(
            browser, "put", other_path, week((2, "WORK", "11:00", "12:00")), etag='"0"'
        ).status_code
        == 200
    )
    assert browser.get(API + path + "weekly/").json() == {**first, "revision": "1"}
    assert SchedulingPolicy.objects.filter(pk__in=[profile.pk, other.pk]).count() == 2
    tenant.status = "ARCHIVED"
    tenant.save(update_fields=["status"])
    failed(browser.get(API + path + "weekly/"), 409, "invalid_transition")


def test_policy_database_constraints_reject_incomplete_and_out_of_bound_values(workspace):
    _, _, profile, _ = workspace
    for data in (
        {"mode": "FIXED", "rolling_days": None},
        {"mode": "ROLLING", "rolling_days": None},
        {"rolling_days": 1, "minimum_notice_minutes": 1440},
        {"revision": 0},
        {"slot_increment_minutes": 7},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            SchedulingPolicy.objects.create(staff_profile=profile, **data)
