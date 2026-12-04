from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from apps.bookings.models import Booking
from apps.payments import callbacks, services, worker
from apps.payments.configuration import Configuration, Profile
from apps.payments.contracts import Outcome, Session
from apps.payments.models import (
    Disposition,
    PaymentApplication,
    PaymentAttempt,
    PaymentEvent,
    PaymentReceipt,
    ReconciliationCase,
)
from apps.scheduling.engine import TEHRAN
from apps.tenants.models import Membership, Role, Tenant
from apps.wallets.models import AccountKind, DepositReservation, Wallet
from apps.wallets.policy import deposit_amount, now_db
from django.db import IntegrityError, ProgrammingError, connection, connections, transaction
from tests.bookings.test_bookings import at, hold, mature_user, post, workspace
from tests.tenants.test_tenants_postgresql import account, public_session
from tests.wallets.test_wallets import amount

pytestmark = pytest.mark.postgresql
TERMS = {"terms_version": 1, "accepted_terms": True}


@pytest.fixture
def committed_payments(django_db_setup, django_db_blocker, settings, monkeypatch):
    profile = Profile("fake", "a" * 64, True)
    settings.PAYMENTS = Configuration(
        enabled=True,
        checkout=True,
        verifier=True,
        public_origin="http://localhost:8001",
        timeout=1,
        default=profile,
        profiles={profile.token: profile},
        callback_keys={"test": "a" * 64},
    )
    for module in ("apps.payments.api", "apps.bookings.api", "apps.payments.callbacks"):
        monkeypatch.setattr(f"{module}.require_budget_for", lambda *_a, **_kw: None)
    monkeypatch.setattr("apps.scheduling.rate_limits.require_budget", lambda *_a: None)
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test_payments"
        yield profile


def top_up(browser, *, key=None, tenant=None, principal="100000"):
    path = (
        "/api/v1/payments/me/top-ups/"
        if tenant is None
        else f"/api/v1/tenants/{tenant}/payments/top-ups/"
    )
    return post(browser, path, {**TERMS, "amount_tomans": principal}, key=key)


def process(identifier):
    worker.process_attempt(identifier)
    PaymentAttempt.objects.filter(pk=identifier).update(next_check_at=now_db())
    worker.process_attempt(identifier)


def new_hold(principal=None, *, start=None):
    with transaction.atomic():
        studio = workspace()
    payer = principal or mature_user()
    browser = public_session(payer)
    if start is None:
        start = (now_db() + timedelta(hours=5)).replace(minute=0, second=0, microsecond=0)
    _, _, _, offering, endpoint = studio
    row = hold(
        browser,
        endpoint,
        [{"id": offering["id"], "configuration_revision": offering["configuration_revision"]}],
        start,
    )
    return row, payer, browser, studio


def checkout(booking, browser, method, *, key=None):
    return post(
        browser,
        f"/api/v1/bookings/{booking.pk}/checkout/",
        {**TERMS, "method": method},
        revision=booking.revision,
        key=key,
    )


def test_exactly_once_personal_and_tenant_funding(committed_payments):
    payer = account()
    browser = public_session(payer)
    with transaction.atomic():
        tenant = Tenant.objects.create()
        Membership.objects.create(tenant=tenant, user=payer, role=Role.OWNER)
    for target, wallet, kind in (
        (None, Wallet.objects.get(user=payer), AccountKind.PERSONAL),
        (tenant.pk, Wallet.objects.get(tenant=tenant), AccountKind.TENANT_FUNDS),
    ):
        key = uuid4()
        result = top_up(browser, key=key, tenant=target)
        assert result.status_code == 202, result.content
        replay = top_up(browser, key=key, tenant=target)
        assert (
            replay.status_code == 200 and replay.json()["attempt_id"] == result.json()["attempt_id"]
        )
        assert top_up(browser, key=key, tenant=target, principal="100001").status_code == 409
        process(result.json()["attempt_id"])
        receipt = PaymentReceipt.objects.get(attempt_id=result.json()["attempt_id"])
        assert services.apply_external(receipt.pk).disposition == Disposition.TOP_UP
        assert amount(wallet, kind) == 100_000


def test_wallet_checkout_rolls_back_then_posts_and_cancellation_refunds(committed_payments):
    row, payer, customer, studio = new_hold()
    wallet = Wallet.objects.get(user=payer)
    path = f"/api/v1/bookings/{row.pk}/checkout/"
    assert customer.get(path).json()["deposit_tomans"] == str(deposit_amount(row.total_tomans))
    denied = checkout(row, customer, "WALLET")
    assert (
        denied.status_code == 409 and denied.json()["error"]["code"] == "wallet_funds_unavailable"
    )
    assert not PaymentAttempt.objects.filter(intent__booking_id=row.pk).exists()
    assert not PaymentReceipt.objects.filter(attempt__intent__booking_id=row.pk).exists()
    funded = top_up(customer)
    assert funded.status_code == 202
    process(funded.json()["attempt_id"])
    confirmed = checkout(row, customer, "WALLET")
    assert confirmed.status_code == 201, confirmed.content
    row.refresh_from_db()
    deposit = deposit_amount(row.total_tomans)
    assert row.state == "CONFIRMED" and amount(wallet, AccountKind.PERSONAL) == 100_000 - deposit
    assert DepositReservation.objects.get(booking_id=row.pk).release_at == row.ends_at + timedelta(
        hours=72
    )
    cancelled = post(studio[2], f"/api/v1/bookings/{row.pk}/cancel/", revision=row.revision)
    assert cancelled.status_code == 200, cancelled.content
    assert amount(wallet, AccountKind.PERSONAL) == 100_000


def test_verified_after_hold_release_credits_once_and_never_resurrects(committed_payments):
    row, payer, browser, _ = new_hold()
    started = checkout(row, browser, "GATEWAY")
    assert started.status_code == 202, started.content
    identifier = started.json()["attempt_id"]
    worker.process_attempt(identifier)
    assert (
        post(browser, f"/api/v1/bookings/{row.pk}/release/", revision=row.revision).status_code
        == 200
    )
    PaymentAttempt.objects.filter(pk=identifier).update(next_check_at=now_db())
    worker.process_attempt(identifier)
    receipt = PaymentReceipt.objects.get(attempt_id=identifier)
    result = services.apply_external(receipt.pk)
    assert result.disposition == Disposition.ALTERNATIVE_CREDIT
    assert services.apply_external(receipt.pk).pk == result.pk
    row.refresh_from_db()
    assert row.state == "CANCELLED" and row.confirmed_at is None
    assert (
        amount(Wallet.objects.get(user=payer), AccountKind.PERSONAL)
        == receipt.principal_tomans
        < 100_000
    )
    assert not DepositReservation.objects.filter(booking=row).exists()


def test_session_latency_records_authority_without_offering_traceable_redirect(
    committed_payments, monkeypatch
):
    row, _, browser, _ = new_hold()
    result = checkout(row, browser, "GATEWAY")
    assert result.status_code == 202
    task = worker.claim(result.json()["attempt_id"])
    attempt, profile, _, _ = task
    monkeypatch.setattr(worker, "now_db", lambda: row.hold_expires_at - timedelta(seconds=29))
    authority = "fake-" + uuid4().hex
    worker.store_initiation(attempt, profile, Session(Outcome.ACCEPTED, authority))
    attempt.refresh_from_db()
    assert attempt.authority == authority and attempt.redirect_until is None
    assert ReconciliationCase.objects.filter(
        attempt=attempt, reason="checkout_window_unavailable"
    ).exists()
    assert browser.get(f"/api/v1/payments/{result.json()['id']}/").json()["checkout_url"] is None


def test_invalid_callback_authority_cannot_bind_lost_initiation(committed_payments, settings):
    profile = Profile("zarinpal-v4", "a" * 64, True)
    settings.PAYMENTS = replace(
        settings.PAYMENTS, default=profile, profiles={profile.token: profile}
    )
    browser = public_session(account())
    started = top_up(browser)
    attempt = PaymentAttempt.objects.get(pk=started.json()["attempt_id"])
    task = worker.claim(attempt.pk)
    # No provider transport configured. Move to recorded unknown with the same attempt.
    assert task is None and attempt.authority is None
    token = callbacks.token_for(attempt)
    path = f"/api/v1/payments/callbacks/zarinpal-v4/{attempt.pk}/{token}/"
    assert browser.get(path + "?Authority=S" + "0" * 35 + "&Status=OK").status_code == 303
    attempt.refresh_from_db()
    assert attempt.authority is None and not PaymentReceipt.objects.filter(attempt=attempt).exists()


def test_verified_receipt_survives_interrupted_application_and_competing_retries(
    committed_payments,
):
    browser = public_session(account())
    attempt_id = top_up(browser).json()["attempt_id"]
    worker.process_attempt(attempt_id)
    PaymentAttempt.objects.filter(pk=attempt_id).update(next_check_at=now_db())
    attempt, _, gateway, _ = worker.claim(attempt_id)
    receipt_id = worker.store_verification(
        attempt, gateway.verify(attempt.authority, attempt.gateway_amount)
    )
    assert not PaymentApplication.objects.filter(receipt_id=receipt_id).exists()
    barrier = Barrier(2, timeout=5)

    def apply():
        try:
            barrier.wait()
            return services.apply_external(receipt_id).pk
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(apply), pool.submit(apply)
        assert first.result(timeout=10) == second.result(timeout=10) == receipt_id
    assert PaymentApplication.objects.filter(receipt_id=receipt_id).count() == 1


def test_provider_and_customer_private_conflicts_classify_without_identifiers(committed_payments):
    tomorrow = now_db().astimezone(TEHRAN).date() + timedelta(days=1)
    start = datetime.combine(tomorrow, time(1, 30), tzinfo=TEHRAN).astimezone(UTC)
    row, _, _, studio = new_hold(start=start)
    tenant, profile, _, offering, _ = studio
    viewer = public_session(mature_user())
    day = row.starts_at.astimezone(TEHRAN).date()
    assert row.starts_at.date() < day
    body = {
        "from": str(day),
        "to": str(day + timedelta(days=1)),
        "offerings": [
            {"id": offering["id"], "configuration_revision": offering["configuration_revision"]}
        ],
    }
    response = post(
        viewer, f"/api/v1/tenants/{tenant.pk}/providers/{profile.pk}/availability/", body
    )
    assert response.status_code == 200, response.content
    match = next(
        slot for slot in response.json()["slots"] if slot["starts_at"] == at(row.starts_at)
    )
    assert match == {"starts_at": at(row.starts_at), "state": "HELD"}
    assert str(row.pk).encode() not in response.content


def test_restricted_roles_and_immutable_receipt(committed_payments):
    owner = account()
    with transaction.atomic():
        tenant = Tenant.objects.create()
        membership = Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
    attempt_id = top_up(public_session(owner)).json()["attempt_id"]
    worker.process_attempt(attempt_id)
    attempt = PaymentAttempt.objects.get(pk=attempt_id)
    params = (
        attempt.pk,
        attempt.profile,
        attempt.authority,
        attempt.gateway_amount,
        attempt.gateway_unit,
        "isolated-" + uuid4().hex,
        None,
    )
    statement = "SELECT public.payments_issue_external(%s,%s,%s,%s,%s,%s,%s)"
    for role in (
        "serviceflow_payment_web",
        "serviceflow_payment_callback",
        "serviceflow_payment_application",
    ):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {role}")
            for sql, args in (
                (statement, params),
                (
                    "INSERT INTO public.wallets_fundingevidence(reference) VALUES (gen_random_uuid())",
                    (),
                ),
                ("UPDATE public.wallets_ledgeraccount SET balance = 1", ()),
            ):
                with pytest.raises(ProgrammingError) as error, transaction.atomic():
                    cursor.execute(sql, args)
                assert error.value.__cause__.sqlstate == "42501"
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE serviceflow_payment_web")
        with (
            pytest.raises(IntegrityError, match="Tenant ownership is permanent"),
            transaction.atomic(),
        ):
            cursor.execute(
                "UPDATE public.tenants_membership SET role = 'MANAGER' WHERE id = %s",
                (membership.pk,),
            )
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE serviceflow_payment_verifier")
        cursor.execute(statement, params)
        receipt_id = cursor.fetchone()[0]
    with pytest.raises(IntegrityError, match="immutable"), transaction.atomic():
        PaymentReceipt.objects.filter(pk=receipt_id).update(principal_tomans=100_001)
    with pytest.raises(IntegrityError, match="immutable"), transaction.atomic():
        PaymentEvent.objects.filter(attempt=attempt).delete()
    services.apply_external(receipt_id)


def test_owner_creation_and_lifecycle_constraints(committed_payments):
    with pytest.raises(IntegrityError, match="exactly one owner"), transaction.atomic():
        Tenant.objects.create()
    owner, teammate = account(), account()
    with transaction.atomic():
        tenant = Tenant.objects.create()
        member = Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
        other = Membership.objects.create(tenant=tenant, user=teammate, role=Role.EMPLOYEE)
    for command in (
        lambda: Membership.objects.filter(pk=member.pk).delete(),
        lambda: Membership.objects.filter(pk=other.pk).update(role=Role.OWNER),
        lambda: Membership.objects.filter(pk=member.pk).update(status="INACTIVE"),
        lambda: Membership.objects.filter(pk=member.pk).update(user=teammate),
        lambda: Tenant.objects.filter(pk=tenant.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            command()
    owner.is_active = False
    owner.save(update_fields=["is_active"])
    assert tenant.memberships.get(role="OWNER").user_id == owner.pk
    assert not Booking.objects.filter(tenant=tenant).exists()


def test_second_independently_verified_top_up_is_preserved_in_reconciliation(committed_payments):
    payer = account()
    browser = public_session(payer)
    first_id = top_up(browser).json()["attempt_id"]
    worker.process_attempt(first_id)
    PaymentAttempt.objects.filter(pk=first_id).update(next_check_at=now_db())
    first, *_ = worker.claim(first_id)
    from apps.payments.contracts import Verification

    worker.store_verification(first, Verification(Outcome.FAILED))
    first.refresh_from_db()
    retry = post(browser, f"/api/v1/payments/{first.intent_id}/retry/", revision=first.revision)
    assert retry.status_code == 202, retry.content
    process(retry.json()["attempt_id"])
    # The original merchant subsequently supplies separate, authoritative transaction proof.
    late = services.scalar(
        "SELECT public.payments_issue_external(%s,%s,%s,%s,%s,%s,%s)",
        first.pk,
        first.profile,
        first.authority,
        first.gateway_amount,
        first.gateway_unit,
        "distinct-" + uuid4().hex,
        None,
    )
    assert services.apply_external(late) is None
    assert PaymentReceipt.objects.get(pk=late).principal_tomans == 100_000
    assert not PaymentApplication.objects.filter(receipt_id=late).exists()
    assert ReconciliationCase.objects.filter(
        attempt=first, reason="duplicate_verified_top_up"
    ).exists()
    assert amount(Wallet.objects.get(user=payer), AccountKind.PERSONAL) == 100_000


def test_competing_wallet_and_gateway_methods_have_one_winner(committed_payments):
    row, payer, customer, _ = new_hold()
    process(top_up(customer).json()["attempt_id"])
    other_browser = public_session(payer)
    barrier = Barrier(2, timeout=5)

    def pay(method, browser):
        try:
            barrier.wait()
            return checkout(row, browser, method).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(pay, "WALLET", customer), pool.submit(pay, "GATEWAY", other_browser)
        statuses = sorted([a.result(timeout=10), b.result(timeout=10)])
    assert statuses in ([201, 412], [202, 409]), statuses
    assert PaymentAttempt.objects.filter(intent__booking_id=row.pk).count() == 1


def test_gateway_reserve_and_distinct_duplicate_booking_payment(committed_payments):
    row, payer, browser, _ = new_hold()
    result = checkout(row, browser, "GATEWAY")
    assert result.status_code == 202, result.content
    first_id = result.json()["attempt_id"]
    worker.process_attempt(first_id)
    PaymentAttempt.objects.filter(pk=first_id).update(next_check_at=now_db())
    first, *_ = worker.claim(first_id)
    from apps.payments.contracts import Verification

    worker.store_verification(first, Verification(Outcome.FAILED))
    second = checkout(row, browser, "GATEWAY")
    assert second.status_code == 202, second.content
    process(second.json()["attempt_id"])
    row.refresh_from_db()
    reserved = DepositReservation.objects.get(booking=row)
    assert row.state == "CONFIRMED"
    assert reserved.origin.amount_tomans == deposit_amount(row.total_tomans)
    assert amount(Wallet.objects.get(user=payer), AccountKind.PERSONAL) == 0
    late = services.scalar(
        "SELECT public.payments_issue_external(%s,%s,%s,%s,%s,%s,%s)",
        first.pk,
        first.profile,
        first.authority,
        first.gateway_amount,
        first.gateway_unit,
        "distinct-" + uuid4().hex,
        None,
    )
    barrier = Barrier(2, timeout=5)

    def apply():
        try:
            barrier.wait()
            return services.apply_external(late).disposition
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(apply), pool.submit(apply)
        assert a.result(timeout=10) == b.result(timeout=10) == Disposition.ALTERNATIVE_CREDIT
    assert Booking.objects.get(pk=row.pk).state == "CONFIRMED"
    assert (
        amount(Wallet.objects.get(user=payer), AccountKind.PERSONAL)
        == reserved.origin.amount_tomans
    )


def test_applied_top_up_notice_relays_once_with_private_email(committed_payments, settings):
    from apps.notifications.contracts import DeliveryGuardRequest, GuardDecision
    from apps.notifications.crypto import decrypt_message
    from apps.notifications.models import NotificationDelivery
    from apps.payments import delivery
    from apps.payments.models import PaymentNoticeIntent

    browser = public_session(account())
    identifier = top_up(browser).json()["attempt_id"]
    process(identifier)
    notice = PaymentNoticeIntent.objects.get(application__receipt__attempt_id=identifier)
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.PUBLIC_SITE_ORIGIN = "http://localhost:5173"
    settings.AUTH_DELIVERY_KEYS = {"test": b"A" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"test": b"D" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "test"
    assert delivery.relay(notice.pk)
    assert not delivery.relay(notice.pk)
    sealed = NotificationDelivery.objects.get(pk=notice.pk)
    message = decrypt_message(sealed, keys=settings.AUTH_DELIVERY_KEYS)
    assert "/app/payments/" in message.text
    assert "100000" not in message.text
    request = DeliveryGuardRequest(
        sealed.pk, notice.pk, "email", sealed.expires_at, message.destination
    )
    with transaction.atomic():
        assert delivery.check_delivery_guard(request) == GuardDecision.SEND
