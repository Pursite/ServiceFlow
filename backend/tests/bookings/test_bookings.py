from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.bookings import api, delivery, payments_boundary, services
from apps.bookings.models import (
    Booking,
    BookingChangeRequest,
    BookingEvent,
    BookingItem,
    ChangeState,
    FinancialAction,
    Party,
    State,
)
from apps.catalog.models import BusinessCategory, StaffService
from apps.notifications.contracts import DeliveryGuardRequest, GuardDecision
from apps.notifications.crypto import decrypt_message
from apps.notifications.models import NotificationDelivery
from apps.scheduling.models import SchedulingPolicy, WeeklyInterval
from apps.tenants.models import Role, Tenant
from django.db import IntegrityError, connection, transaction
from django.test import Client
from psycopg.types.range import Range
from tests.catalog.test_tenant_catalog_postgresql import (
    add_offering,
    add_publishable_address,
    provision,
)
from tests.tenants.test_tenants_postgresql import API, account, public_session, write

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]
NOW = datetime(2031, 12, 1, 4, tzinfo=UTC)
FIRST = datetime(2031, 12, 1, 5, 30, tzinfo=UTC)
ROOT = "/api/v1/bookings/"


def post(browser, path, data=None, revision=None, key=None, **headers):
    if revision is not None:
        headers["HTTP_IF_MATCH"] = f'"{revision}"'
    return browser.post(
        path,
        data or {},
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
        **headers,
    )


def at(instant):
    return instant.isoformat().replace("+00:00", "Z")


def mature_user():
    user = account()
    user.first_name, user.last_name = "Synthetic", "Participant"
    user.phone_number = "+989120000%03d" % (user.pk % 1000)
    user.phone_verified_at = NOW
    user.save(update_fields=["first_name", "last_name", "phone_number", "phone_verified_at"])
    return user


def workspace(provider=None):
    provider = provider or mature_user()
    with transaction.atomic():
        tenant = Tenant.objects.create(name="Synthetic Booking Studio")
        category = BusinessCategory.objects.create(
            slug=f"booking-{uuid4().hex}", name="Synthetic category"
        )
        profile = provision(tenant, provider, Role.OWNER)
    add_publishable_address(tenant, category)
    profile.is_provider_enabled = True
    profile.save(update_fields=["is_provider_enabled"])
    policy = SchedulingPolicy.objects.create(staff_profile=profile)
    for weekday in range(7):
        WeeklyInterval.objects.create(
            policy=policy, weekday=weekday, kind="WORK", minutes=Range(0, 1440)
        )
    provider_browser = public_session(provider)
    result = add_offering(
        provider_browser, f"{tenant.pk}/catalog/", is_active=True, name="Synthetic service"
    )
    assert result.status_code == 201, result.content
    offering = result.json()
    endpoint = API + f"{tenant.pk}/providers/{profile.pk}/holds/"
    return tenant, profile, provider_browser, offering, endpoint


@pytest.fixture
def setup_booking(monkeypatch, settings):
    settings.BOOKINGS_PREVIEW_HOLDS = True
    monkeypatch.setattr(api, "require_budget_for", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    monkeypatch.setattr("apps.scheduling.rate_limits.require_budget", lambda *_args: None)
    monkeypatch.setattr(delivery, "now_db", lambda: NOW)
    monkeypatch.setattr(services, "now_db", lambda: NOW)
    tenant, profile, provider, offering, endpoint = workspace()
    customer = public_session(mature_user())
    ordered = [{"id": offering["id"], "configuration_revision": offering["configuration_revision"]}]
    return tenant, profile, provider, customer, ordered, endpoint


def hold(customer, endpoint, ordered, start=FIRST, key=None):
    result = post(customer, endpoint, {"starts_at": at(start), "offerings": ordered}, key=key)
    assert result.status_code == 201, result.content
    row = Booking.objects.get(pk=result.json()["id"])
    return row


def verify_deposit(row, monkeypatch, reference=None):
    receipt = payments_boundary.VerifiedDeposit(
        reference or uuid4(),
        row.pk,
        2,
        "TOMAN",
        row.total_tomans,
        row.deposit_policy,
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)
    return receipt, payments_boundary.confirm_verified_deposit(row.pk, receipt.reference)


def flush_constraints():
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")


def error(response, status, code):
    assert response.status_code == status, response.content
    assert response.json()["error"]["code"] == code


def test_hold_profile_preview_and_replay(setup_booking, settings, monkeypatch):
    _, _, _, customer, ordered, endpoint = setup_booking
    payload = {"starts_at": at(FIRST), "offerings": ordered}
    assert post(Client(), endpoint, payload).status_code == 403
    error(post(public_session(account()), endpoint, payload), 409, "booking_profile_required")
    settings.BOOKINGS_PREVIEW_HOLDS = False
    error(post(customer, endpoint, payload), 503, "booking_hold_unavailable")
    settings.BOOKINGS_PREVIEW_HOLDS = True
    key = uuid4()
    row = hold(customer, endpoint, ordered, key=key)
    assert row.hold_expires_at == NOW + timedelta(minutes=12)
    assert row.occupancy.count() == 2
    assert post(customer, endpoint, payload, key=key).status_code == 200
    error(post(customer, endpoint, payload), 409, "booking_customer_hold_limit")
    monkeypatch.setattr(services, "now_db", lambda: row.hold_expires_at)
    assert hold(customer, endpoint, ordered).pk != row.pk
    replay = post(customer, endpoint, payload, key=key)
    assert replay.status_code == 200 and replay.json()["state"] == "EXPIRED"
    flush_constraints()


def test_db_defers_cardinality_scope_and_identity_but_freezes_terms(setup_booking):
    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    flush_constraints()
    other = mature_user()
    item = row.items.first()
    for mutation in (
        lambda: row.occupancy.filter(role=Party.PROVIDER).delete(),
        lambda: row.occupancy.filter(role=Party.CUSTOMER).update(user=other),
        lambda: row.occupancy.update(blocking=False),
        lambda: row.occupancy.filter(role=Party.CUSTOMER).update(
            separation=Range(row.starts_at, row.ends_at)
        ),
        lambda: row.occupancy.filter(role=Party.PROVIDER).update(physical=Range(None, row.ends_at)),
        lambda: Booking.objects.filter(pk=row.pk).update(
            total_tomans=row.total_tomans + 1, revision=2
        ),
        lambda: Booking.objects.filter(pk=row.pk).update(provider=other, revision=2),
        lambda: row.items.update(price_tomans=99),
        lambda: row.items.all().delete(),
        lambda: BookingItem.objects.create(
            booking=row,
            tenant_id=row.tenant_id,
            staff_profile_id=row.staff_profile_id,
            offering_id=item.offering_id,
            service_id=item.service_id,
            position=2,
            offering_revision=1,
            name="Synthetic duplicate",
            name_fa="Synthetic duplicate",
            description="",
            description_fa="",
            price_tomans=0,
            duration_minutes=1,
            buffer_before_minutes=0,
            buffer_after_minutes=0,
        ),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            mutation()
            flush_constraints()
    assert row.occupancy.count() == 2 and row.items.count() == 1


def test_provider_and_customer_spacing_across_tenants_and_cross_role(setup_booking, monkeypatch):
    tenant, profile, _, customer, ordered, endpoint = setup_booking
    first = hold(customer, endpoint, ordered)
    verify_deposit(first, monkeypatch)
    _, _, _, other_own, other_endpoint = workspace()
    other_ordered = [
        {"id": other_own["id"], "configuration_revision": other_own["configuration_revision"]}
    ]
    error(
        post(
            customer,
            other_endpoint,
            {"starts_at": at(FIRST + timedelta(minutes=45)), "offerings": other_ordered},
        ),
        409,
        "booking_time_unavailable",
    )
    second = hold(customer, other_endpoint, other_ordered, FIRST + timedelta(minutes=60))
    assert second.starts_at == FIRST + timedelta(hours=1)
    different_customer = public_session(mature_user())
    _, _, _, duplicate, duplicate_endpoint = workspace(profile.membership.user)
    same_provider = [
        {"id": duplicate["id"], "configuration_revision": duplicate["configuration_revision"]}
    ]
    error(
        post(
            different_customer,
            duplicate_endpoint,
            {"starts_at": at(FIRST), "offerings": same_provider},
        ),
        409,
        "booking_time_unavailable",
    )
    customer_as_provider = first.customer
    _, _, _, cross, cross_endpoint = workspace(customer_as_provider)
    cross_ordered = [{"id": cross["id"], "configuration_revision": cross["configuration_revision"]}]
    error(
        post(
            different_customer, cross_endpoint, {"starts_at": at(FIRST), "offerings": cross_ordered}
        ),
        409,
        "booking_time_unavailable",
    )
    response = post(
        customer,
        API + f"{tenant.pk}/providers/{profile.pk}/availability/",
        {"from": "2031-12-01", "to": "2031-12-02", "offerings": ordered},
    )
    assert response.status_code == 200 and at(FIRST) not in response.json()["starts_at"]
    flush_constraints()


@pytest.mark.parametrize("proposer_role", ["customer", "provider"])
def test_bilateral_cancellation_preserves_terms_and_records_obligation(
    setup_booking, monkeypatch, proposer_role
):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    receipt, event = verify_deposit(row, monkeypatch)
    assert payments_boundary.confirm_verified_deposit(row.pk, receipt.reference).pk == event.pk
    path = ROOT + f"{row.pk}/"
    first, second = (customer, provider) if proposer_role == "customer" else (provider, customer)
    proposed = post(
        first, path + "change-requests/", {"type": "CANCEL", "reason": "Synthetic reason"}, 2
    )
    assert proposed.status_code == 201, proposed.content
    assert row.occupancy.filter(blocking=True).count() == 2
    decision = path + f"change-requests/{proposed.json()['id']}/decision/"
    assert post(first, decision, {"decision": "ACCEPT"}, 3).status_code == 404
    assert post(second, decision, {"decision": "ACCEPT"}, 3).status_code == 200
    row.refresh_from_db()
    assert row.state == State.CANCELLED
    assert row.verified_deposit_tomans == 2 and row.total_tomans == 20
    assert not row.occupancy.filter(blocking=True).exists()
    assert (
        row.events.get(kind="mutually_cancelled").financial_action == FinancialAction.RETURN_DEPOSIT
    )
    assert post(public_session(mature_user()), path + "cancel/", revision=4).status_code == 404
    flush_constraints()


@pytest.mark.parametrize(
    "side, expected",
    [
        ("customer", FinancialAction.ALLOCATE_DEPOSIT),
        ("provider", FinancialAction.RETURN_AND_COMPENSATE),
    ],
)
def test_unilateral_cancellation_records_financial_intent(
    setup_booking, monkeypatch, side, expected
):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    browser = customer if side == "customer" else provider
    result = post(browser, ROOT + f"{row.pk}/cancel/", revision=2)
    assert result.status_code == 200, result.content
    assert row.events.get(kind=f"{side}_cancelled").financial_action == expected
    flush_constraints()


def test_reschedule_conflict_keeps_original_and_ignores_only_own_occupancy(
    setup_booking, monkeypatch
):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    path = ROOT + f"{row.pk}/"
    proposed_start = FIRST + timedelta(minutes=15)
    result = post(
        provider,
        path + "change-requests/",
        {"type": "RESCHEDULE", "proposed_starts_at": at(proposed_start)},
        2,
    )
    assert result.status_code == 201, result.content
    another = public_session(mature_user())
    contender = hold(another, endpoint, ordered, FIRST + timedelta(minutes=30))
    decision = path + f"change-requests/{result.json()['id']}/decision/"
    error(post(customer, decision, {"decision": "ACCEPT"}, 3), 409, "booking_time_unavailable")
    row.refresh_from_db()
    assert row.starts_at == FIRST and row.revision == 3
    assert row.changes.first().state == ChangeState.PENDING
    assert post(another, ROOT + f"{contender.pk}/release/", revision=1).status_code == 200
    StaffService.objects.filter(pk=ordered[0]["id"]).update(
        is_active=False, price_tomans=12, duration_minutes=40
    )
    decision_response = post(customer, decision, {"decision": "ACCEPT"}, 3)
    assert decision_response.status_code == 200, decision_response.content
    row.refresh_from_db()
    assert row.starts_at == proposed_start and row.original_starts_at == FIRST
    assert row.duration_minutes == 30 and row.total_tomans == 20
    flush_constraints()


def test_verified_late_receipt_is_durably_reconciled_without_resurrection(
    setup_booking, monkeypatch
):
    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    monkeypatch.setattr(services, "now_db", lambda: row.hold_expires_at)
    receipt, event = verify_deposit(row, monkeypatch)
    assert event.kind == "confirmation_reconciliation_required"
    assert payments_boundary.confirm_verified_deposit(row.pk, receipt.reference).pk == event.pk
    assert BookingEvent.objects.filter(receipt_reference=receipt.reference).count() == 1
    row.refresh_from_db()
    assert row.state == State.EXPIRED and row.verified_receipt is None
    assert not row.occupancy.filter(blocking=True).exists()
    flush_constraints()


def test_protects_active_capacity_and_preserves_history_on_withdrawal(setup_booking, monkeypatch):
    tenant, profile, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    error(
        write(provider, "put", f"{tenant.pk}/scheduling/me/weekly/", {"intervals": []}, etag='"1"'),
        409,
        "schedule_has_active_bookings",
    )
    error(
        write(
            provider,
            "put",
            f"{tenant.pk}/members/{profile.pk}/provider-eligibility/",
            {"enabled": False},
        ),
        409,
        "provider_has_active_bookings",
    )
    error(
        write(provider, "post", f"{tenant.pk}/archive/", etag=f'"{tenant.revision}"'),
        409,
        "provider_has_active_bookings",
    )
    tenant.status = "DRAFT"
    tenant.save(update_fields=["status"])
    assert customer.get(ROOT + f"{row.pk}/").status_code == 200
    assert provider.get(ROOT + f"{row.pk}/").status_code == 200
    summary = provider.get(API + f"{tenant.pk}/bookings/").json()["results"][0]
    assert set(summary).isdisjoint({"items", "customer_id", "total_tomans", "reason"})
    flush_constraints()


def test_notification_relay_deduplicates_and_revokes_superseded_request(
    setup_booking, monkeypatch, settings
):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    settings.AUTH_DELIVERY_KEYS = {"test": b"a" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"test": b"b" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.PUBLIC_SITE_ORIGIN = "http://127.0.0.1:5173"
    path = ROOT + f"{row.pk}/"
    response = post(
        customer, path + "change-requests/", {"type": "CANCEL", "reason": "Never in notice"}, 2
    )
    assert response.status_code == 201
    change = BookingChangeRequest.objects.get(pk=response.json()["id"])
    intent = row.events.get(kind="change_requested").notices.get()
    delivery.relay(intent.pk)
    delivery.relay(intent.pk)
    intent.refresh_from_db()
    assert NotificationDelivery.objects.filter(pk=intent.delivery_id).count() == 1
    notice = decrypt_message(
        NotificationDelivery.objects.get(pk=intent.delivery_id), keys=settings.AUTH_DELIVERY_KEYS
    )
    assert "Never in notice" not in notice.text and "Synthetic service" not in notice.text
    assert "/app/appointments" in notice.text
    assert (
        post(
            provider, path + f"change-requests/{change.pk}/decision/", {"decision": "REJECT"}, 3
        ).status_code
        == 200
    )
    assert (
        delivery.check_delivery_guard(
            DeliveryGuardRequest(
                intent.delivery_id,
                intent.pk,
                "sms",
                change.deadline,
                row.provider.phone_number,
            )
        )
        == GuardDecision.CANCEL
    )
    assert row.occupancy.filter(blocking=True).count() == 2


@pytest.mark.parametrize("cutoff_age, status", [(0, 409), (1, 200)])
def test_change_cutoff_uses_authoritative_clock(setup_booking, monkeypatch, cutoff_age, status):
    _, _, _, customer, ordered, endpoint = setup_booking
    StaffService.objects.filter(pk=ordered[0]["id"]).update(buffer_before_minutes=5)
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    monkeypatch.setattr(
        services, "now_db", lambda: services.prep_start(row) - timedelta(seconds=cutoff_age)
    )
    response = post(customer, ROOT + f"{row.pk}/cancel/", revision=2)
    assert response.status_code == status


def test_preview_is_disabled_in_production_and_no_confirmation_url(setup_booking, settings):
    _, _, _, customer, ordered, endpoint = setup_booking
    settings.PRODUCTION = True
    error(
        post(customer, endpoint, {"starts_at": at(FIRST), "offerings": ordered}),
        503,
        "booking_hold_unavailable",
    )
    assert post(customer, ROOT + f"{uuid4()}/confirm/").status_code == 404


def test_hold_release_prevents_later_receipt_confirmation(setup_booking, monkeypatch):
    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    assert post(customer, ROOT + f"{row.pk}/release/", revision=1).status_code == 200
    receipt, event = verify_deposit(row, monkeypatch)
    assert event.kind == "confirmation_reconciliation_required"
    assert payments_boundary.confirm_verified_deposit(row.pk, receipt.reference).pk == event.pk
    row.refresh_from_db()
    assert row.state == State.CANCELLED and row.verified_receipt is None
    flush_constraints()


def test_expiring_request_and_history_create_no_attendance_fact(setup_booking, monkeypatch):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    path = ROOT + f"{row.pk}/"
    response = post(provider, path + "change-requests/", {"type": "CANCEL"}, 2)
    assert response.status_code == 201
    change = row.changes.get()
    monkeypatch.setattr(services, "now_db", lambda: change.deadline)
    error(
        post(customer, path + f"change-requests/{change.pk}/decision/", {"decision": "ACCEPT"}, 3),
        409,
        "booking_change_elapsed",
    )
    change.refresh_from_db()
    row.refresh_from_db()
    assert change.state == ChangeState.EXPIRED and row.state == State.CONFIRMED
    assert row.occupancy.filter(blocking=True).count() == 2
    monkeypatch.setattr(services, "now_db", lambda: row.ends_at)
    detail = customer.get(path).json()
    assert detail["phase"] == "PAST" and detail["state"] == "CONFIRMED"
    assert detail["allowed_actions"] == []
    flush_constraints()


def test_owner_recovery_is_audited_and_requires_disabled_provider(setup_booking, monkeypatch):
    tenant, _, owner, customer, _, _ = setup_booking
    provider_user = mature_user()
    member = provision(tenant, provider_user, Role.EMPLOYEE)
    member.is_provider_enabled = True
    member.save(update_fields=["is_provider_enabled"])
    policy = SchedulingPolicy.objects.create(staff_profile=member)
    WeeklyInterval.objects.create(
        policy=policy, weekday=FIRST.weekday(), kind="WORK", minutes=Range(0, 1440)
    )
    provider = public_session(provider_user)
    offering = add_offering(
        provider, f"{tenant.pk}/catalog/", is_active=True, name="Synthetic second service"
    ).json()
    ordered = [{"id": offering["id"], "configuration_revision": offering["configuration_revision"]}]
    row = hold(customer, API + f"{tenant.pk}/providers/{member.pk}/holds/", ordered)
    verify_deposit(row, monkeypatch)
    path = API + f"{tenant.pk}/bookings/{row.pk}/recovery-cancellation/"
    assert post(owner, path, revision=2).status_code == 404
    provider_user.is_active = False
    provider_user.save(update_fields=["is_active"])
    assert post(customer, path, revision=2).status_code == 404
    result = post(owner, path, revision=2)
    assert result.status_code == 200, result.content
    assert "items" not in result.json()
    assert row.events.get(kind="recovery_cancelled").actor_id == int(owner.session["_auth_user_id"])
    flush_constraints()


def test_multi_service_snapshot_and_occupancy_match_scheduling(setup_booking):
    tenant, profile, provider, customer, ordered, endpoint = setup_booking
    StaffService.objects.filter(pk=ordered[0]["id"]).update(
        buffer_before_minutes=5, buffer_after_minutes=10
    )
    SchedulingPolicy.objects.filter(pk=profile.pk).update(appointment_gap_minutes=10)
    other = add_offering(
        provider,
        f"{tenant.pk}/catalog/",
        is_active=True,
        name="Synthetic second service",
        price_tomans="30",
        duration_minutes=20,
        buffer_before_minutes=15,
        buffer_after_minutes=5,
    ).json()
    ordered.append({"id": other["id"], "configuration_revision": other["configuration_revision"]})
    row = hold(customer, endpoint, ordered)
    assert list(row.items.values_list("name", flat=True)) == [
        "Synthetic service",
        "Synthetic second service",
    ]
    assert row.total_tomans == 50 and row.duration_minutes == 65
    provider_span = row.occupancy.get(role=Party.PROVIDER).physical
    assert provider_span == Range(FIRST - timedelta(minutes=5), FIRST + timedelta(minutes=75))
    customer_span = row.occupancy.get(role=Party.CUSTOMER).separation
    assert customer_span == Range(FIRST, FIRST + timedelta(minutes=95))
    flush_constraints()


def test_db_item_scope_rejects_another_tenants_offering(setup_booking):
    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    _, _, _, other, _ = workspace()
    foreign = StaffService.objects.get(pk=other["id"])
    item = row.items.first()
    data = {
        field.attname: getattr(item, field.attname)
        for field in BookingItem._meta.fields
        if not field.primary_key
    }
    data.update(offering_id=foreign.pk, service_id=foreign.service_id, position=2)
    with (
        pytest.raises(IntegrityError, match="booking_item_offering_scope_fk"),
        transaction.atomic(),
    ):
        BookingItem.objects.create(**data)
        flush_constraints()


def test_manager_summary_excludes_other_roles_and_private_details(setup_booking, monkeypatch):
    tenant, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    manager_user = mature_user()
    provision(tenant, manager_user, Role.MANAGER)
    manager = public_session(manager_user)
    assert manager.get(API + f"{tenant.pk}/bookings/").json()["results"] == []
    assert manager.get(ROOT + f"{row.pk}/").status_code == 404
    assert post(manager, ROOT + f"{row.pk}/cancel/", revision=2).status_code == 404


def test_platform_recovery_needs_permission_and_no_eligible_owner(
    setup_booking, monkeypatch, settings
):
    from django.contrib.auth.models import Permission

    _, profile, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    staff = account()
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    browser = Client()
    browser.force_login(staff)
    path = f"/admin/bookings/booking/{row.pk}/resolve-provider/"
    command = {"revision": "2", "idempotency_key": str(uuid4())}
    assert browser.post(path, command).status_code == 302
    staff.user_permissions.add(Permission.objects.get(codename="recover_provider_booking"))
    assert browser.post(path, command).status_code == 302
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    settings.SITE_OWNER_USER_ID = staff.pk
    browser.force_login(staff)
    assert browser.post(path, command).status_code == 404
    provider_user = profile.membership.user
    provider_user.is_active = False
    provider_user.save(update_fields=["is_active"])
    result = browser.post(path, command)
    assert result.status_code == 200, result.content
    assert set(result.json()) == {"id", "state", "revision"}
    assert row.events.get(kind="recovery_cancelled").actor_id == staff.pk
    flush_constraints()


def test_provider_hold_quota_counts_only_live_global_holds(setup_booking, monkeypatch):
    _, profile, _, customer, ordered, endpoint = setup_booking
    _, _, _, second_offering, second_endpoint = workspace(profile.membership.user)
    alternative = [
        {
            "id": second_offering["id"],
            "configuration_revision": second_offering["configuration_revision"],
        }
    ]
    for index in range(4):
        browser = customer if index == 0 else public_session(mature_user())
        hold(browser, endpoint, ordered, FIRST + timedelta(hours=index))
    fifth = public_session(mature_user())
    payload = {"starts_at": at(FIRST + timedelta(hours=5)), "offerings": alternative}
    error(post(fifth, second_endpoint, payload), 409, "booking_provider_hold_limit")
    monkeypatch.setattr(services, "now_db", lambda: NOW + timedelta(minutes=12))
    assert post(fifth, second_endpoint, payload).status_code == 201
    assert (
        Booking.objects.filter(provider_id=profile.membership.user_id, state=State.EXPIRED).count()
        == 4
    )
    flush_constraints()


def test_customer_name_is_current_and_only_for_confirmed_assigned_provider(
    setup_booking, monkeypatch, django_assert_max_num_queries
):
    tenant, _, provider, customer, ordered, endpoint = setup_booking
    held = hold(customer, endpoint, ordered)
    path = ROOT + f"{held.pk}/"
    assert "customer_name" not in provider.get(path).json()
    assert provider.get(ROOT + "me/provider/").json()["results"] == []
    verify_deposit(held, monkeypatch)
    held.customer.first_name, held.customer.last_name = "Corrected", "Name"
    held.customer.save(update_fields=["first_name", "last_name"])

    assert provider.get(path, HTTP_ACCEPT_LANGUAGE="fa").json()["customer_name"] == "Corrected Name"
    assert "customer_name" not in customer.get(path).json()
    assert "customer_name" not in customer.get(ROOT + "me/customer/").json()["results"][0]
    assert "customer_name" not in provider.get(API + f"{tenant.pk}/bookings/").json()["results"][0]
    outsider = public_session(mature_user())
    assert outsider.get(path).status_code == 404

    another = public_session(mature_user())
    second = hold(another, endpoint, ordered, FIRST + timedelta(hours=2))
    verify_deposit(second, monkeypatch)
    with django_assert_max_num_queries(5):
        history = provider.get(ROOT + "me/provider/").json()["results"]
    assert [row["customer_name"] for row in history] == ["Corrected Name", "Synthetic Participant"]

    monkeypatch.setattr(services, "now_db", lambda: held.starts_at)
    assert provider.get(path).json()["phase"] == "ONGOING"
    monkeypatch.setattr(services, "now_db", lambda: held.ends_at)
    past = provider.get(ROOT + "me/provider/?view=past").json()["results"]
    assert past[0]["customer_name"] == "Corrected Name"

    assert post(another, ROOT + f"{second.pk}/cancel/", revision=2).status_code == 200
    cancelled = provider.get(ROOT + "me/provider/?view=cancelled").json()["results"]
    assert cancelled[0]["customer_name"] == "Synthetic Participant"
    flush_constraints()


def test_history_is_append_only_and_a_revision_requires_its_event(setup_booking, monkeypatch):
    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    _, confirmed = verify_deposit(row, monkeypatch)
    flush_constraints()

    changes = [
        lambda: BookingEvent.objects.filter(pk=confirmed.pk).update(correlation_id=uuid4()),
        lambda: BookingEvent.objects.filter(pk=row.events.get(kind="hold_created").pk).delete(),
        lambda: Booking.objects.filter(pk=row.pk).update(revision=3),
    ]
    for mutation in changes:
        with pytest.raises(IntegrityError), transaction.atomic():
            mutation()
            flush_constraints()
    with (
        pytest.raises(IntegrityError, match="Booking history is protected"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("TRUNCATE bookings_bookingnoticeintent, bookings_bookingevent CASCADE")

    assert row.events.count() == 2
    row.refresh_from_db()
    assert row.state == State.CONFIRMED and row.revision == 2
    assert row.occupancy.filter(blocking=True).count() == 2


def test_change_history_remains_scoped_and_terminal(setup_booking, monkeypatch):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    path = ROOT + f"{row.pk}/change-requests/"
    assert post(customer, path, {"type": "CANCEL"}, 2).status_code == 201
    change = row.changes.get()
    assert "request" not in provider.get(ROOT + f"{row.pk}/").json()["allowed_actions"]
    assert (
        post(provider, path + f"{change.pk}/decision/", {"decision": "REJECT"}, 3).status_code
        == 200
    )
    flush_constraints()
    assert "request" in provider.get(ROOT + f"{row.pk}/").json()["allowed_actions"]
    with pytest.raises(IntegrityError), transaction.atomic():
        BookingChangeRequest.objects.filter(pk=change.pk).update(reason="Rewritten")
    with pytest.raises(IntegrityError), transaction.atomic():
        BookingChangeRequest.objects.filter(pk=change.pk).update(
            state=ChangeState.PENDING, decided_at=None, decided_by=None
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM bookings_bookingchangerequest WHERE id=%s", [change.pk])

    other = hold(public_session(mature_user()), endpoint, ordered, FIRST + timedelta(hours=2))
    with pytest.raises(IntegrityError), transaction.atomic():
        BookingEvent.objects.create(
            booking=other,
            actor=change.proposer,
            change=change,
            kind="change_requested",
            recorded_at=NOW,
            revision=3,
            previous_state=State.CONFIRMED,
            previous_start=row.starts_at,
            next_state=State.CONFIRMED,
            next_start=row.starts_at,
        )
        flush_constraints()
    change.refresh_from_db()
    assert change.state == ChangeState.REJECTED
    assert row.events.filter(kind="change_rejected").count() == 1


@pytest.mark.parametrize("started", [False, True])
def test_booking_email_fallback_needs_proof_of_no_sms_submission(
    setup_booking, monkeypatch, settings, started
):
    from apps.notifications import worker
    from apps.notifications.contracts import ProviderUnavailable
    from apps.notifications.models import DeliveryAttempt
    from django.utils import timezone

    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    settings.AUTH_DELIVERY_KEYS = {"test": b"a" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"test": b"b" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.PUBLIC_SITE_ORIGIN = "http://127.0.0.1:5173"
    row.customer.email_verified_at = NOW
    row.customer.save(update_fields=["email_verified_at"])
    intent = row.events.get(kind="confirmed").notices.get(recipient_id=row.customer_id)
    assert delivery.relay(intent.pk) == "relayed"
    intent.refresh_from_db()
    sms = NotificationDelivery.objects.get(pk=intent.delivery_id)
    assert sms.channel == "sms"

    sms.outcome_code = "provider_unavailable"
    if started:
        DeliveryAttempt.objects.create(
            delivery=sms, number=1, provider_route=sms.provider_route, started_at=timezone.now()
        )
        sms.attempt_count = 1
    sms.save(update_fields=["outcome_code", "attempt_count"])

    # Leave the SMS in place when its pinned configuration can serve the original request.
    assert delivery.relay(intent.pk) == "deferred"
    intent.refresh_from_db()
    monkeypatch.setattr(delivery, "now_db", lambda: intent.next_attempt_at)

    def unavailable(route, *, channel, request):
        assert route == sms.provider_route and channel == "sms"
        assert request.template == sms.template and request.locale == sms.locale
        assert request.recipient == row.customer.phone_number
        raise ProviderUnavailable()

    monkeypatch.setattr(worker, "current_registry", lambda: SimpleNamespace(resolve=unavailable))
    assert delivery.relay(intent.pk) == ("deferred" if started else "replaced")
    assert delivery.relay(intent.pk) != "replaced"
    sms.refresh_from_db()
    intent.refresh_from_db()
    if started:
        assert sms.state == "queued" and intent.delivery_id == sms.pk
    else:
        assert sms.state == "cancelled" and sms.ciphertext is None
        email = NotificationDelivery.objects.get(pk=intent.delivery_id)
        assert email.channel == "email" and email.guard_ref == intent.pk
        assert NotificationDelivery.objects.filter(guard_ref=intent.pk).count() == 2


def test_moving_back_does_not_revive_a_stale_placement_notice(setup_booking, monkeypatch):
    _, _, provider, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    verify_deposit(row, monkeypatch)
    original_notice = row.events.get(kind="confirmed").notices.get(recipient_id=row.customer_id)
    path = ROOT + f"{row.pk}/change-requests/"
    for revision, start in ((2, FIRST + timedelta(hours=2)), (4, FIRST)):
        proposed = post(
            provider, path, {"type": "RESCHEDULE", "proposed_starts_at": at(start)}, revision
        )
        assert proposed.status_code == 201
        decision = post(
            customer,
            path + proposed.json()["id"] + "/decision/",
            {"decision": "ACCEPT"},
            revision + 1,
        )
        assert decision.status_code == 200
    row.refresh_from_db()
    assert row.starts_at == FIRST
    assert delivery.relay(original_notice.pk) == "skipped"
    original_notice.refresh_from_db()
    assert original_notice.delivery_id is None
    flush_constraints()


def test_maintenance_reports_expiry_without_sensitive_fields(setup_booking, monkeypatch):
    import json
    from io import StringIO

    from django.core.management import call_command

    _, _, _, customer, ordered, endpoint = setup_booking
    row = hold(customer, endpoint, ordered)
    monkeypatch.setattr(services, "now_db", lambda: row.hold_expires_at)
    monkeypatch.setattr(delivery, "now_db", lambda: row.hold_expires_at)
    output = StringIO()
    call_command("maintain_bookings", limit=1, stdout=output)
    data = json.loads(output.getvalue())
    assert data["event"] == "booking_maintenance" and data["holds"] == {"expired": 1}
    assert data["oldest_due_seconds"] == 0
    assert str(row.pk) not in output.getvalue() and row.customer.email not in output.getvalue()
    flush_constraints()
