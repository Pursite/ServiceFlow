from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.bookings import api, delivery, maintenance, payments_boundary, services
from apps.bookings.models import Booking, BookingEvent, ChangeState, State
from apps.notifications.models import NotificationDelivery
from apps.notifications.worker import process_delivery
from apps.tenants.services import TenantError
from django.db import connection, connections, transaction
from tests.tenants.test_tenants_postgresql import public_session, write

from .test_bookings import FIRST, NOW, ROOT, at, hold, mature_user, post, verify_deposit, workspace

pytestmark = pytest.mark.postgresql
DATABASE_CLOCK = services.now_db


@pytest.fixture
def committed_bookings(django_db_setup, django_db_blocker, monkeypatch, settings):
    settings.BOOKINGS_PREVIEW_HOLDS = True
    monkeypatch.setattr(api, "require_budget_for", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    clock = [NOW]
    monkeypatch.setattr(services, "now_db", lambda: clock[0])
    monkeypatch.setattr(delivery, "now_db", lambda: clock[0])
    monkeypatch.setattr("apps.scheduling.rate_limits.require_budget", lambda *_args: None)
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test_bookings"
        # This lane owns a disposable database. Protected booking history survives each test.
        provider = mature_user()
        customers = [mature_user(), mature_user()]
        studios = [workspace(provider), workspace(provider)]
        browsers = [public_session(person) for person in customers]
        yield clock, studios, browsers


def offering(studio):
    return [{"id": studio[3]["id"], "configuration_revision": studio[3]["configuration_revision"]}]


def test_simultaneous_cross_tenant_holds_for_global_provider_only_allow_one(committed_bookings):
    _, studios, browsers = committed_bookings

    def attempt(index):
        return post(
            browsers[index],
            studios[index][-1],
            {
                "starts_at": at(FIRST),
                "offerings": offering(studios[index]),
            },
        ).status_code

    barrier = Barrier(2, timeout=5)

    def synchronized(index):
        try:
            barrier.wait()
            return attempt(index)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(synchronized, range(2))) == [201, 409]


def test_late_receipt_observes_clock_after_wait_and_has_one_disposition(
    committed_bookings, monkeypatch
):
    clock, studios, browsers = committed_bookings
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    receipt = payments_boundary.VerifiedDeposit(
        uuid4(), row.pk, 2, "TOMAN", row.total_tomans, row.deposit_policy
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)
    waiting = Event()
    lock = services._lock_bookings

    def mark_wait(*args, **kwargs):
        waiting.set()
        return lock(*args, **kwargs)

    monkeypatch.setattr(services, "_lock_bookings", mark_wait)

    def pay():
        try:
            return payments_boundary.confirm_verified_deposit(row.pk, receipt.reference)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Booking.objects.select_for_update().get(pk=row.pk)
            job = pool.submit(pay)
            assert waiting.wait(timeout=3)
            clock[0] = row.hold_expires_at
        result = job.result(timeout=10)
    assert result.kind == "confirmation_reconciliation_required"
    assert Booking.objects.get(pk=row.pk).state == State.EXPIRED
    assert BookingEvent.objects.filter(receipt_reference=receipt.reference).count() == 1


def race(*operations):
    barrier = Barrier(len(operations), timeout=5)

    def synchronized(operation):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '10s'")
            barrier.wait()
            return operation()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        return list(pool.map(synchronized, operations, timeout=15))


def request_hold(browser, studio, start=FIRST):
    return post(browser, studio[-1], {"starts_at": at(start), "offerings": offering(studio)})


def propose_move(browser, row, start):
    path = ROOT + f"{row.pk}/change-requests/"
    response = post(
        browser, path, {"type": "RESCHEDULE", "proposed_starts_at": at(start)}, revision=2
    )
    assert response.status_code == 201, response.content
    return path + response.json()["id"] + "/decision/"


def test_customer_hold_quota_serializes_across_providers(committed_bookings):
    _, studios, browsers = committed_bookings
    other = workspace()
    customer = User.objects.get(pk=int(browsers[0].session["_auth_user_id"]))
    second_browser = public_session(customer)
    results = race(
        lambda: request_hold(browsers[0], studios[0]),
        lambda: request_hold(second_browser, other, FIRST + timedelta(hours=2)),
    )
    assert sorted(result.status_code for result in results) == [201, 409]
    assert Booking.objects.filter(customer=customer, state=State.HELD).count() == 1
    assert next(r for r in results if r.status_code == 409).json()["error"]["code"] == (
        "booking_customer_hold_limit"
    )


def test_global_account_cross_role_conflicts_serialize(committed_bookings):
    _, studios, browsers = committed_bookings
    other = workspace()
    results = race(
        lambda: request_hold(browsers[0], studios[0]),
        lambda: request_hold(studios[0][2], other),
    )
    assert sorted(result.status_code for result in results) == [201, 409]
    assert next(r for r in results if r.status_code == 409).json()["error"]["code"] == (
        "booking_time_unavailable"
    )
    winner = Booking.objects.get(pk=next(r for r in results if r.status_code == 201).json()["id"])
    assert winner.occupancy.filter(blocking=True).count() == 2


def test_cancel_and_accept_move_share_booking_revision(committed_bookings, monkeypatch):
    _, studios, browsers = committed_bookings
    tenant, _, provider, _, endpoint = studios[0]
    row = hold(browsers[0], endpoint, offering(studios[0]))
    verify_deposit(row, monkeypatch)
    start = FIRST + timedelta(hours=2)
    decision = propose_move(browsers[0], row, start)
    cancelled, moved = race(
        lambda: post(browsers[0], ROOT + f"{row.pk}/cancel/", revision=3),
        lambda: post(provider, decision, {"decision": "ACCEPT"}, revision=3),
    )
    row.refresh_from_db()
    assert (
        row.tenant_id == tenant.pk
        and row.revision == 4
        and row.events.filter(revision=4).count() == 1
    )
    if cancelled.status_code == 200:
        assert moved.status_code in (409, 412)
        assert row.state == State.CANCELLED and not row.occupancy.filter(blocking=True).exists()
        assert row.changes.get().state == ChangeState.SUPERSEDED
    else:
        assert moved.status_code == 200 and cancelled.status_code == 412
        assert row.state == State.CONFIRMED and row.starts_at == start
        assert row.changes.get().state == ChangeState.ACCEPTED


def test_accept_move_and_competing_hold_have_one_winner(committed_bookings, monkeypatch):
    _, studios, browsers = committed_bookings
    _, _, provider, _, endpoint = studios[0]
    row = hold(browsers[0], endpoint, offering(studios[0]))
    verify_deposit(row, monkeypatch)
    start = FIRST + timedelta(hours=2)
    decision = propose_move(browsers[0], row, start)
    moved, admitted = race(
        lambda: post(provider, decision, {"decision": "ACCEPT"}, revision=3),
        lambda: request_hold(browsers[1], studios[1], start),
    )
    row.refresh_from_db()
    assert row.occupancy.filter(blocking=True).count() == 2
    if moved.status_code == 200:
        assert admitted.status_code == 409 and row.starts_at == start and row.revision == 4
        assert row.changes.get().state == ChangeState.ACCEPTED
    else:
        assert admitted.status_code == 201 and moved.status_code == 409
        assert row.starts_at == FIRST and row.revision == 3
        assert row.changes.get().state == ChangeState.PENDING


@pytest.mark.parametrize("operation", ["calendar", "provider", "archive"])
def test_capacity_mutation_and_admission_are_serialized(committed_bookings, operation):
    _, studios, browsers = committed_bookings
    tenant, profile, provider, _, _ = studios[0]
    tenant.refresh_from_db()
    commands = {
        "calendar": ("put", f"{tenant.pk}/scheduling/me/weekly/", {"intervals": []}, '"1"'),
        "provider": (
            "put",
            f"{tenant.pk}/members/{profile.pk}/provider-eligibility/",
            {"enabled": False},
            None,
        ),
        "archive": ("post", f"{tenant.pk}/archive/", None, f'"{tenant.revision}"'),
    }
    method, path, data, revision = commands[operation]
    mutated, admitted = race(
        lambda: write(provider, method, path, data, etag=revision),
        lambda: request_hold(browsers[0], studios[0]),
    )
    if admitted.status_code == 201:
        assert mutated.status_code == 409, mutated.content
        assert (
            Booking.objects.get(pk=admitted.json()["id"]).occupancy.filter(blocking=True).count()
            == 2
        )
    else:
        assert mutated.status_code in (200, 204), mutated.content
        assert admitted.status_code in (404, 409), admitted.content
        assert not Booking.objects.filter(tenant=tenant).exists()


def test_same_receipt_across_bookings_has_only_one_disposition(committed_bookings, monkeypatch):
    _, studios, browsers = committed_bookings
    left = hold(browsers[0], studios[0][-1], offering(studios[0]))
    other = workspace()
    right = hold(browsers[1], other[-1], offering(other))
    receipt = payments_boundary.VerifiedDeposit(
        uuid4(), left.pk, 2, "TOMAN", left.total_tomans, left.deposit_policy
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)

    def confirm(identifier):
        try:
            return payments_boundary.confirm_verified_deposit(identifier, receipt.reference).kind
        except TenantError as error:
            return error.code

    assert race(lambda: confirm(left.pk), lambda: confirm(right.pk)) == [
        "confirmed",
        "booking_receipt_conflict",
    ]
    assert BookingEvent.objects.filter(receipt_reference=receipt.reference).count() == 1
    right.refresh_from_db()
    assert right.state == State.HELD and right.verified_receipt is None


def test_maintenance_and_late_release_record_one_hold_expiry(committed_bookings):
    clock, studios, browsers = committed_bookings
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    clock[0] = row.hold_expires_at
    _, response = race(
        lambda: maintenance._expire_hold(row.pk),
        lambda: post(browsers[0], ROOT + f"{row.pk}/release/", revision=1),
    )
    assert response.status_code == 409
    row.refresh_from_db()
    assert row.state == State.EXPIRED and row.revision == 2
    assert row.events.filter(kind="hold_expired").count() == 1
    assert not row.occupancy.filter(blocking=True).exists()


def test_maintenance_and_late_decision_keep_original_commitment(committed_bookings, monkeypatch):
    clock, studios, browsers = committed_bookings
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    verify_deposit(row, monkeypatch)
    decision = propose_move(browsers[0], row, FIRST + timedelta(hours=2))
    clock[0] = row.changes.get().deadline
    _, result = race(
        lambda: maintenance._expire_request(row.pk),
        lambda: post(studios[0][2], decision, {"decision": "ACCEPT"}, revision=3),
    )
    assert result.status_code == 409
    row.refresh_from_db()
    assert row.revision == 4 and row.starts_at == FIRST
    assert row.changes.get().state == ChangeState.EXPIRED
    assert row.events.filter(kind="change_expired").count() == 1
    assert row.occupancy.filter(blocking=True).count() == 2


def test_provider_quota_race_uses_global_live_hold_count(committed_bookings):
    clock, studios, _ = committed_bookings
    contenders = [public_session(mature_user()) for _ in range(5)]
    first = hold(contenders[0], studios[0][-1], offering(studios[0]))
    clock[0] += timedelta(minutes=5)
    hold(contenders[1], studios[0][-1], offering(studios[0]), FIRST + timedelta(hours=1))
    hold(contenders[2], studios[1][-1], offering(studios[1]), FIRST + timedelta(hours=2))
    responses = race(
        lambda: request_hold(contenders[3], studios[0], FIRST + timedelta(hours=3)),
        lambda: request_hold(contenders[4], studios[1], FIRST + timedelta(hours=4)),
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    loser = 0 if responses[0].status_code == 409 else 1
    assert responses[loser].json()["error"]["code"] == "booking_provider_hold_limit"
    clock[0] = first.hold_expires_at
    assert (
        request_hold(contenders[3 + loser], studios[loser], FIRST + timedelta(hours=5)).status_code
        == 201
    )
    first.refresh_from_db()
    assert first.state == State.EXPIRED and first.events.filter(kind="hold_expired").count() == 1
    assert Booking.objects.filter(provider_id=first.provider_id, state=State.HELD).count() == 4


def test_postgresql_clock_observes_deadline_after_lock(committed_bookings, monkeypatch):
    _, studios, browsers = committed_bookings
    now = DATABASE_CLOCK()
    # Admit a valid twelve-minute hold whose creation instant leaves one second on the database clock.
    start = (now + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    created_at = now - services.HOLD_LIFETIME + timedelta(seconds=1.5)
    monkeypatch.setattr(services, "now_db", lambda: created_at)
    row = hold(browsers[0], studios[0][-1], offering(studios[0]), start)
    monkeypatch.setattr(services, "now_db", DATABASE_CLOCK)
    receipt = payments_boundary.VerifiedDeposit(
        uuid4(), row.pk, 2, "TOMAN", row.total_tomans, row.deposit_policy
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)
    waiting = Event()
    lock = services._lock_bookings

    def mark_wait(*args, **kwargs):
        waiting.set()
        return lock(*args, **kwargs)

    def confirm():
        try:
            return payments_boundary.confirm_verified_deposit(row.pk, receipt.reference)
        finally:
            connections.close_all()

    monkeypatch.setattr(services, "_lock_bookings", mark_wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Booking.objects.select_for_update().get(pk=row.pk)
            job = pool.submit(confirm)
            assert waiting.wait(timeout=3)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_sleep(GREATEST(0, extract(epoch FROM %s - clock_timestamp())))",
                    [row.hold_expires_at],
                )
        result = job.result(timeout=10)
    assert result.kind == "confirmation_reconciliation_required"
    assert result.recorded_at >= row.hold_expires_at
    assert Booking.objects.get(pk=row.pk).state == State.EXPIRED


def test_confirm_first_and_expiry_cannot_change_confirmed_occupancy(
    committed_bookings, monkeypatch
):
    clock, studios, browsers = committed_bookings
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    receipt = payments_boundary.VerifiedDeposit(
        uuid4(), row.pk, 2, "TOMAN", row.total_tomans, row.deposit_policy
    )
    held, proceed = Event(), Event()

    def resolve(_):
        held.set()
        assert proceed.wait(timeout=5)
        return receipt

    def confirm():
        try:
            return payments_boundary.confirm_verified_deposit(row.pk, receipt.reference)
        finally:
            connections.close_all()

    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", resolve)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(confirm)
        try:
            assert held.wait(timeout=5)
            assert maintenance._expire_hold(row.pk) == "unchanged"
        finally:
            proceed.set()
        assert job.result(timeout=8).kind == "confirmed"
    clock[0] = row.hold_expires_at
    assert maintenance._expire_hold(row.pk) == "unchanged"
    row.refresh_from_db()
    assert row.state == State.CONFIRMED and row.occupancy.filter(blocking=True).count() == 2


def test_relay_and_worker_do_not_duplicate_delivery(committed_bookings, monkeypatch, settings):
    _, studios, browsers = committed_bookings
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    verify_deposit(row, monkeypatch)
    settings.AUTH_DELIVERY_KEYS = {"test": b"a" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"test": b"b" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.PUBLIC_SITE_ORIGIN = "http://127.0.0.1:5173"
    intent = row.events.get(kind="confirmed").notices.get(recipient_id=row.customer_id)
    assert (
        race(lambda: delivery.relay(intent.pk), lambda: delivery.relay(intent.pk)).count("relayed")
        == 1
    )
    intent.refresh_from_db()

    def work():
        process_delivery(
            intent.delivery_id, check_guard=None, check_booking=delivery.check_delivery_guard
        )

    race(work, work, lambda: delivery.relay(intent.pk))
    outbox = NotificationDelivery.objects.get(pk=intent.delivery_id)
    assert outbox.state == "accepted" and outbox.attempts.count() == 1


def test_concurrent_relay_creates_only_one_alternative_channel(
    committed_bookings, monkeypatch, settings
):
    from apps.notifications import worker
    from apps.notifications.contracts import ProviderUnavailable

    _, studios, browsers = committed_bookings
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    verify_deposit(row, monkeypatch)
    settings.AUTH_DELIVERY_KEYS = {"test": b"a" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"test": b"b" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.PUBLIC_SITE_ORIGIN = "http://127.0.0.1:5173"

    intent = row.events.get(kind="confirmed").notices.get(recipient_id=row.customer_id)
    assert delivery.relay(intent.pk) == "relayed"
    intent.refresh_from_db()
    sms_id = intent.delivery_id

    def unavailable(_, **kwargs):
        raise ProviderUnavailable()

    monkeypatch.setattr(worker, "current_registry", lambda: SimpleNamespace(resolve=unavailable))
    process_delivery(sms_id, check_guard=None, resolve_provider=unavailable)
    results = race(lambda: delivery.relay(intent.pk), lambda: delivery.relay(intent.pk))

    assert results.count("replaced") == 1
    sms = NotificationDelivery.objects.get(pk=sms_id)
    intent.refresh_from_db()
    assert sms.state == "cancelled" and sms.attempt_count == 0 and not sms.attempts.exists()
    assert NotificationDelivery.objects.get(pk=intent.delivery_id).channel == "email"
    assert NotificationDelivery.objects.filter(guard_ref=intent.pk).count() == 2
