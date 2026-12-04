from datetime import timedelta
from uuid import uuid4

import pytest
from apps.accounts.models import OwnerIdentity, User
from apps.bookings import payments_boundary
from apps.bookings.models import Booking, State
from apps.tenants import payout
from apps.tenants.models import (
    Membership,
    Role,
    Tenant,
    TenantLegalDetails,
    TenantPayoutReviewAudit,
)
from apps.tenants.services import TenantError
from apps.wallets import api, delivery, eligibility, selectors, services
from apps.wallets.models import (
    AccountKind,
    CompensationObligation,
    DepositReservation,
    FundingEvidence,
    LedgerPosting,
    NoticePurpose,
    Wallet,
    WalletNoticeIntent,
    WalletOperation,
)
from apps.wallets.policy import now_db
from django.contrib.auth.models import Permission
from django.db import IntegrityError, connection, transaction
from django.test import Client
from tests.bookings.test_bookings import (
    ROOT,
    at,
    flush_constraints,
    hold,
    mature_user,
    post,
    workspace,
)
from tests.tenants.test_tenants_postgresql import account, public_session

from .test_policy import synthetic_sheba

pytestmark = pytest.mark.postgresql


def make_studio(provider=None):
    tenant, profile, browser, offering, endpoint = workspace(provider)
    ordered = [{"id": offering["id"], "configuration_revision": offering["configuration_revision"]}]
    return tenant, profile, browser, endpoint, ordered


def admission(studio, customer, start):
    return post(customer, studio[3], {"starts_at": at(start), "offerings": studio[4]})


def fund(wallet, amount=100_000):
    evidence = FundingEvidence.objects.create(
        reference=uuid4(),
        purpose="TOP_UP",
        method="GATEWAY",
        wallet=wallet,
        amount_tomans=amount,
        verified_at=now_db(),
    )
    return services.record_verified_top_up(evidence.pk)


def reserve(monkeypatch, studio, customer, clock, *, amount=2, method="GATEWAY", start=None):
    row = hold(customer, studio[3], studio[4], start=start or clock[0] + timedelta(hours=2))
    evidence = FundingEvidence.objects.create(
        reference=uuid4(),
        purpose="BOOKING",
        method=method,
        booking=row,
        amount_tomans=amount,
        total_tomans=row.total_tomans,
        deposit_policy=row.deposit_policy,
        verified_at=now_db(),
    )
    receipt = payments_boundary.VerifiedDeposit(
        evidence.pk,
        row.pk,
        amount,
        "TOMAN",
        row.total_tomans,
        row.deposit_policy,
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)
    event = payments_boundary.confirm_verified_deposit(row.pk, receipt.reference)
    assert event.kind == "confirmed"
    operation = services.apply_booking_event(event.pk)
    return Booking.objects.get(pk=row.pk), operation


def cancel(row, actor):
    result = post(actor, ROOT + f"{row.pk}/cancel/", revision=row.revision)
    assert result.status_code == 200, result.content
    event = row.events.get(kind__in=("customer_cancelled", "provider_cancelled"))
    return services.apply_booking_event(event.pk)


def amount(wallet, kind):
    return wallet.accounts.get(kind=kind).balance


def settlement(studio, obligation, *, key=None, revision=1):
    return post(
        studio[2],
        f"/api/v1/tenants/{studio[0].pk}/wallet/compensations/{obligation.pk}/settle/",
        revision=revision,
        key=key,
    )


@pytest.mark.usefixtures("serviceflow_db")
def test_owner_creation_backed_by_postgres_and_no_artificial_money():
    person = account()
    tenants = Tenant.objects.bulk_create([Tenant(), Tenant()])
    Membership.objects.bulk_create(
        [Membership(tenant=tenant, user=person, role=Role.OWNER) for tenant in tenants]
    )
    assert Wallet.objects.filter(user=person).count() == 1
    assert Wallet.objects.filter(tenant__in=tenants).count() == 2
    assert not WalletOperation.objects.exists()
    assert amount(Wallet.objects.get(user=person), AccountKind.PERSONAL) == 0
    with pytest.raises(IntegrityError), transaction.atomic():
        Wallet.objects.create(user=person)
        flush_constraints()
    with pytest.raises(IntegrityError), transaction.atomic():
        Wallet.objects.filter(user=person).delete()
        flush_constraints()


@pytest.mark.usefixtures("serviceflow_db")
def test_top_up_replay_and_database_guards():
    wallet = Wallet.objects.get(user=account())
    operation = fund(wallet)
    assert services.record_verified_top_up(operation.evidence_id).pk == operation.pk
    assert amount(wallet, AccountKind.PERSONAL) == 100_000
    assert LedgerPosting.objects.filter(journal_id=operation.pk).count() == 2
    flush_constraints()
    for sql in (
        "UPDATE wallets_walletoperation SET amount_tomans=amount_tomans",
        "DELETE FROM wallets_ledgerposting",
        "TRUNCATE wallets_ledgerposting",
        "UPDATE wallets_fundingevidence SET amount_tomans=amount_tomans",
        "UPDATE wallets_journalentry SET sealed_at=sealed_at",
    ):
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql)


@pytest.mark.usefixtures("serviceflow_db")
def test_deferrable_checks_reject_unsealed_and_unbalanced_journals():
    wallet = Wallet.objects.get(user=account())
    with pytest.raises(IntegrityError), transaction.atomic():
        op = WalletOperation.objects.create(
            kind="TOP_UP",
            wallet=wallet,
            source=uuid4(),
            correlation_id=uuid4(),
            recorded_at=now_db(),
            amount_tomans=100_000,
        )
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO wallets_journalentry VALUES (%s, NULL)", (op.pk,))
        flush_constraints()


@pytest.mark.parametrize("method", ["GATEWAY", "WALLET"])
@pytest.mark.usefixtures("serviceflow_db")
def test_confirm_release_and_retry(monkeypatch, wallet_clock, method):
    studio = make_studio()
    user = mature_user()
    customer = public_session(user)
    wallet = Wallet.objects.get(user=user)
    if method == "WALLET":
        fund(wallet)
    row, operation = reserve(monkeypatch, studio, customer, wallet_clock, method=method)
    tenant = Wallet.objects.get(tenant=studio[0])
    reservation = DepositReservation.objects.get(booking=row)
    assert reservation.release_at == row.ends_at + timedelta(hours=72)
    assert amount(tenant, AccountKind.TENANT_RESERVED) == 2
    assert amount(wallet, AccountKind.PERSONAL) == (99_998 if method == "WALLET" else 0)
    assert services.apply_booking_event(operation.booking_event_id).pk == operation.pk
    released = services.release_deposit(row.pk)
    assert services.release_deposit(row.pk).pk == released.pk
    assert amount(tenant, AccountKind.TENANT_FUNDS) == 2
    assert amount(tenant, AccountKind.TENANT_RESERVED) == 0
    flush_constraints()


@pytest.mark.usefixtures("serviceflow_db")
def test_unfunded_customer_cannot_spend_or_leave_partial_postings(monkeypatch, wallet_clock):
    studio = make_studio()
    user = mature_user()
    with pytest.raises(TenantError, match="wallet_funds_unavailable"):
        reserve(monkeypatch, studio, public_session(user), wallet_clock, method="WALLET")
    assert not DepositReservation.objects.exists()
    assert not WalletOperation.objects.exists()
    assert amount(Wallet.objects.get(user=user), AccountKind.PERSONAL) == 0


@pytest.mark.usefixtures("serviceflow_db")
def test_cancel_provider_refund_assessment_and_manual_settlement(monkeypatch, wallet_clock):
    studio = make_studio()
    user = mature_user()
    row, _ = reserve(monkeypatch, studio, public_session(user), wallet_clock)
    operation = cancel(row, studio[2])
    obligation = CompensationObligation.objects.get(assessment=operation)
    customer = Wallet.objects.get(user=user)
    tenant = Wallet.objects.get(tenant=studio[0])
    owner_id = studio[1].membership.user_id
    before = obligation.due_at - timedelta(microseconds=1)
    assert not eligibility.is_restricted(studio[0].pk, now=before)
    assert eligibility.is_restricted(studio[0].pk, now=obligation.due_at)
    assert obligation.due_at == obligation.assessed_at + timedelta(hours=48)
    assert amount(customer, AccountKind.PERSONAL) == 2
    assert amount(tenant, AccountKind.PAYABLE) == 8
    assert selectors.balances(tenant, owner_id=owner_id)["net_tomans"] == -8
    assert settlement(studio, obligation).status_code == 409
    fund(tenant)
    assert eligibility.is_restricted(studio[0].pk)
    assert amount(customer, AccountKind.PERSONAL) == 2
    key = uuid4()
    response = settlement(studio, obligation, key=key)
    assert response.status_code == 200, response.content
    assert settlement(studio, obligation, key=key).json() == response.json()
    assert not eligibility.is_restricted(studio[0].pk)
    assert amount(customer, AccountKind.PERSONAL) == 10
    assert amount(customer, AccountKind.RECEIVABLE) == 0
    assert amount(tenant, AccountKind.TENANT_FUNDS) == 99_992
    assert amount(tenant, AccountKind.PAYABLE) == 0
    assert set(
        WalletNoticeIntent.objects.filter(operation_id=response.json()["id"]).values_list(
            "purpose", flat=True
        )
    ) == {"CREDITED", "REOPENED"}
    flush_constraints()


@pytest.mark.parametrize(("actual", "historical_difference"), [(10, False), (14, True)])
@pytest.mark.usefixtures("serviceflow_db")
def test_zero_extra_refunds_actual_without_creating_restriction(
    monkeypatch, wallet_clock, actual, historical_difference
):
    studio = make_studio()
    customer = mature_user()
    row, _ = reserve(monkeypatch, studio, public_session(customer), wallet_clock, amount=actual)
    operation = cancel(row, studio[2])
    assert operation.historical_difference is historical_difference
    assert operation.compensation_tomans == 0
    assert not CompensationObligation.objects.exists()
    assert not eligibility.is_restricted(studio[0].pk)
    assert amount(Wallet.objects.get(user=customer), AccountKind.PERSONAL) == actual
    assert list(WalletNoticeIntent.objects.values_list("purpose", flat=True)) == ["REFUND"]


@pytest.mark.usefixtures("serviceflow_db")
def test_reschedule_then_mutual_cancellation_uses_original_funds(monkeypatch, wallet_clock):
    studio = make_studio()
    user = mature_user()
    customer = public_session(user)
    row, operation = reserve(monkeypatch, studio, customer, wallet_clock)
    actions = ROOT + f"{row.pk}/change-requests/"
    proposed = row.starts_at + timedelta(hours=2)
    result = post(studio[2], actions, {"type": "RESCHEDULE", "proposed_starts_at": at(proposed)}, 2)
    assert result.status_code == 201, result.content
    assert (
        post(
            customer, actions + result.json()["id"] + "/decision/", {"decision": "ACCEPT"}, 3
        ).status_code
        == 200
    )
    event = row.events.get(kind="rescheduled")
    wallet_op = services.apply_booking_event(event.pk)
    assert wallet_op.pk == services.apply_booking_event(event.pk).pk
    row.refresh_from_db()
    reservation = DepositReservation.objects.get(booking=row)
    assert reservation.origin_id == operation.pk
    assert reservation.release_at == row.ends_at + timedelta(hours=72)
    result = post(customer, actions, {"type": "CANCEL"}, 4)
    assert result.status_code == 201, result.content
    assert (
        post(
            studio[2], actions + result.json()["id"] + "/decision/", {"decision": "ACCEPT"}, 5
        ).status_code
        == 200
    )
    event = row.events.get(kind="mutually_cancelled")
    services.apply_booking_event(event.pk)
    assert amount(Wallet.objects.get(user=user), AccountKind.PERSONAL) == 2
    assert not CompensationObligation.objects.exists()


@pytest.mark.usefixtures("serviceflow_db")
def test_customer_cancellation_preserves_original_deadline(monkeypatch, wallet_clock):
    studio = make_studio()
    user = mature_user()
    customer = public_session(user)
    row, _ = reserve(monkeypatch, studio, customer, wallet_clock)
    reservation = DepositReservation.objects.get(booking=row)
    cancel(row, customer)
    reservation.refresh_from_db()
    assert reservation.state == "RESERVED" and reservation.release_at == row.ends_at + timedelta(
        hours=72
    )
    assert amount(Wallet.objects.get(user=user), AccountKind.PERSONAL) == 0


@pytest.mark.usefixtures("serviceflow_db")
def test_overdue_blocks_new_availability_holds_and_confirmation_only(monkeypatch, wallet_clock):
    studio = make_studio()
    customer = public_session(mature_user())
    other_customer = public_session(mature_user())
    debtor, _ = reserve(monkeypatch, studio, customer, wallet_clock)
    cancel(debtor, studio[2])
    obligation = CompensationObligation.objects.get()
    wallet_clock[0] = obligation.due_at - timedelta(minutes=5)
    future = obligation.due_at + timedelta(hours=4)
    holding_customer = public_session(mature_user())
    held = hold(holding_customer, studio[3], studio[4], start=future)
    existing, _ = reserve(
        monkeypatch,
        studio,
        other_customer,
        wallet_clock,
        start=obligation.due_at + timedelta(hours=2),
    )
    wallet_clock[0] = obligation.due_at
    appointment = obligation.due_at + timedelta(hours=6)
    denied = admission(studio, customer, appointment)
    assert (
        denied.status_code == 409
        and denied.json()["error"]["code"] == "booking_admission_unavailable"
    )
    url = studio[3].replace("/holds/", "/availability/")
    response = post(
        customer,
        url,
        {
            "offerings": studio[4],
            "from": appointment.date().isoformat(),
            "to": (appointment.date() + timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 409
    receipt = payments_boundary.VerifiedDeposit(
        uuid4(), held.pk, 2, "TOMAN", held.total_tomans, held.deposit_policy
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)
    event = payments_boundary.confirm_verified_deposit(held.pk, receipt.reference)
    assert event.kind == "confirmation_reconciliation_required"
    assert payments_boundary.confirm_verified_deposit(held.pk, receipt.reference).pk == event.pk
    held.refresh_from_db()
    assert held.state == State.HELD
    assert Booking.objects.get(pk=existing.pk).state == State.CONFIRMED
    assert existing.occupancy.filter(blocking=True).count() == 2
    actions = ROOT + f"{existing.pk}/change-requests/"
    proposed = existing.starts_at + timedelta(minutes=30)
    reschedule = post(
        other_customer, actions, {"type": "RESCHEDULE", "proposed_starts_at": at(proposed)}, 2
    )
    assert reschedule.status_code == 201, reschedule.content
    assert (
        post(
            studio[2], actions + reschedule.json()["id"] + "/decision/", {"decision": "ACCEPT"}, 3
        ).status_code
        == 200
    )
    existing.refresh_from_db()
    assert existing.starts_at == proposed
    assert post(other_customer, ROOT + f"{existing.pk}/cancel/", revision=4).status_code == 200
    unrelated = make_studio(studio[1].membership.user)
    assert admission(unrelated, customer, appointment).status_code == 201


@pytest.mark.usefixtures("serviceflow_db")
def test_reminder_and_overdue_are_independent_of_restriction(monkeypatch, wallet_clock):
    studio = make_studio()
    row, _ = reserve(monkeypatch, studio, public_session(mature_user()), wallet_clock)
    cancel(row, studio[2])
    obligation = CompensationObligation.objects.get()
    reminder = WalletNoticeIntent.objects.get(purpose=NoticePurpose.REMINDER)
    assert reminder.due_at == obligation.assessed_at + timedelta(hours=42)
    assert (
        not delivery.due_notices(reminder.due_at - timedelta(microseconds=1))
        .filter(pk=reminder.pk)
        .exists()
    )
    assert delivery.due_notices(reminder.due_at).filter(pk=reminder.pk).exists()
    owner = studio[1].membership.user
    assert delivery._relevant(reminder, owner, reminder.due_at)
    assert not delivery._relevant(reminder, owner, obligation.due_at)
    assert delivery.relay(reminder.pk) == "skipped"
    assert delivery.queue_overdue(obligation.pk) == "created"
    assert delivery.queue_overdue(obligation.pk) == "unchanged"
    assert not delivery.overdue_to_notify(now_db()).filter(pk=obligation.pk).exists()
    assert eligibility.is_restricted(studio[0].pk)


@pytest.mark.usefixtures("serviceflow_db")
def test_payout_permissions_masking_and_revision_invalidation(monkeypatch, settings):
    monkeypatch.setattr(api, "require_budget_for", lambda *_a, **_kw: None)
    settings.TENANT_PAYOUT_COLLECTION_ENABLED = True
    settings.TENANT_PAYOUT_KEYS = {"test": b"P" * 32}
    settings.TENANT_PAYOUT_ACTIVE_KEY_ID = "test"
    owner = account()
    tenant = Tenant.objects.create()
    Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
    TenantLegalDetails.objects.create(tenant=tenant, legal_type="NATURAL_PERSON")
    identity = OwnerIdentity.objects.create(
        user=owner,
        status="APPROVED",
        key_id="test",
        nonce=b"0" * 12,
        ciphertext=b"0" * 26,
        submitted_at=now_db(),
    )
    browser = public_session(owner)
    path = f"/api/v1/tenants/{tenant.pk}/payout-account/"
    sheba = synthetic_sheba(910)
    result = browser.put(
        path, {"sheba": sheba}, content_type="application/json", HTTP_IF_MATCH='"0"'
    )
    assert result.status_code == 200, result.content
    assert result.json()["masked_sheba"].endswith("0910") and sheba.encode() not in result.content
    assert public_session(account()).get(path).status_code == 404
    staff = account()
    User.objects.filter(pk=staff.pk).update(is_staff=True)
    staff.refresh_from_db()
    with pytest.raises(TenantError, match="forbidden"):
        payout.review(staff, tenant.pk, 1, "VERIFIED", evidence_sheba=sheba)
    staff.user_permissions.add(Permission.objects.get(codename="review_payout_account"))
    with pytest.raises(TenantError, match="forbidden"):
        payout.review(User.objects.get(pk=staff.pk), tenant.pk, 1, "VERIFIED", evidence_sheba=sheba)
    reviewer = User.objects.create_superuser(
        username="payout-site-owner", password="Synthetic-Payout-Passphrase"
    )
    settings.SITE_OWNER_USER_ID = reviewer.pk
    payout.review(reviewer, tenant.pk, 1, "VERIFIED", evidence_sheba=sheba)
    assert browser.get(path).json()["status"] == "VERIFIED"
    assert TenantPayoutReviewAudit.objects.count() == 1
    flush_constraints()
    identity.revision += 1
    identity.save(update_fields=["revision"])
    assert browser.get(path).json()["status"] == "REQUIRES_REVERIFICATION"
    assert Client().get(path).status_code == 403


@pytest.mark.usefixtures("serviceflow_db")
def test_several_due_obligations_require_each_payment(monkeypatch, wallet_clock):
    studio = make_studio()
    first_customer = public_session(mature_user())
    second_customer = public_session(mature_user())
    first, _ = reserve(monkeypatch, studio, first_customer, wallet_clock)
    second, _ = reserve(
        monkeypatch,
        studio,
        second_customer,
        wallet_clock,
        start=first.starts_at + timedelta(hours=2),
    )
    first_debt = CompensationObligation.objects.get(assessment=cancel(first, studio[2]))
    second_debt = CompensationObligation.objects.get(assessment=cancel(second, studio[2]))
    tenant = Wallet.objects.get(tenant=studio[0])
    fund(tenant)
    assert settlement(studio, second_debt).status_code == 200
    assert eligibility.is_restricted(studio[0].pk)
    assert not WalletNoticeIntent.objects.filter(purpose=NoticePurpose.REOPENED).exists()
    assert settlement(studio, first_debt).status_code == 200
    assert not eligibility.is_restricted(studio[0].pk)
    assert WalletNoticeIntent.objects.filter(purpose=NoticePurpose.REOPENED).count() == 1
    assert amount(tenant, AccountKind.TENANT_FUNDS) == 99_984


@pytest.mark.usefixtures("serviceflow_db")
def test_private_wallet_projections_use_integer_strings_and_scoped_access(
    monkeypatch, wallet_clock
):
    studio = make_studio()
    user = mature_user()
    customer = public_session(user)
    row, _ = reserve(monkeypatch, studio, customer, wallet_clock)
    operation = cancel(row, studio[2])
    path = f"/api/v1/tenants/{studio[0].pk}/wallet/"
    assert customer.get(path).status_code == 404
    assert studio[2].get(path).json()["financially_restricted"]
    personal = customer.get("/api/v1/wallets/me/")
    assert personal.headers["Cache-Control"] == "no-store"
    assert personal.json()["available_tomans"] == "2"
    assert personal.json()["receivable_tomans"] == "8"
    assert (
        customer.get("/api/v1/wallets/me/compensations/").json()["results"][0]["status"]
        == "OVERDUE"
    )
    operation = customer.get("/api/v1/wallets/me/transactions/").json()["results"][0]
    assert set(operation) == {
        "id",
        "kind",
        "amount_tomans",
        "compensation_tomans",
        "recorded_at",
        "price_unit",
    }


@pytest.mark.usefixtures("serviceflow_db")
def test_financial_notice_guard_preserves_owner_and_denies_disabled_recipient(
    monkeypatch, wallet_clock, settings
):
    from apps.notifications.contracts import DeliveryGuardRequest, GuardDecision
    from apps.notifications.crypto import decrypt_message
    from apps.notifications.models import NotificationDelivery

    studio = make_studio()
    customer = public_session(mature_user())
    row, _ = reserve(monkeypatch, studio, customer, wallet_clock)
    operation = cancel(row, studio[2])
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.PUBLIC_SITE_ORIGIN = "http://127.0.0.1:5173"
    settings.AUTH_DELIVERY_KEYS = {"test": b"A" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"test": b"D" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "test"
    intent = WalletNoticeIntent.objects.get(
        operation=operation, purpose=NoticePurpose.OWNER_NEGATIVE
    )
    assert delivery.relay(intent.pk) == "relayed"
    assert delivery.relay(intent.pk) == "unchanged"
    sealed = NotificationDelivery.objects.get(pk=intent.pk)
    message = decrypt_message(sealed, keys=settings.AUTH_DELIVERY_KEYS)
    assert "/app/businesses/" in message.text
    assert str(row.pk) not in message.text
    guard = DeliveryGuardRequest(
        sealed.pk, intent.pk, "email", sealed.expires_at, message.destination
    )
    assert delivery.check_delivery_guard(guard) == GuardDecision.SEND
    with pytest.raises(IntegrityError), transaction.atomic():
        Membership.objects.filter(pk=studio[1].membership_id).update(role=Role.MANAGER)
    with pytest.raises(IntegrityError), transaction.atomic():
        Membership.objects.create(tenant=studio[0], user=account(), role=Role.OWNER)
    assert delivery.check_delivery_guard(guard) == GuardDecision.SEND
    User.objects.filter(pk=studio[1].membership.user_id).update(is_active=False)
    assert delivery.check_delivery_guard(guard) == GuardDecision.CANCEL


@pytest.mark.usefixtures("serviceflow_db")
def test_maintenance_recovers_overdue_work_without_repeating_or_paying(monkeypatch, wallet_clock):
    from io import StringIO

    from django.core.management import call_command

    studio = make_studio()
    user = mature_user()
    row, _ = reserve(monkeypatch, studio, public_session(user), wallet_clock)
    operation = cancel(row, studio[2])
    obligation = CompensationObligation.objects.get(assessment=operation)
    assert eligibility.is_restricted(studio[0].pk)
    assert not WalletNoticeIntent.objects.filter(
        obligation=obligation, purpose=NoticePurpose.OVERDUE
    ).exists()
    outputs = [StringIO(), StringIO()]
    for output in outputs:
        call_command("maintain_wallets", "--limit", "10", stdout=output)
    assert '"created": 1' in outputs[0].getvalue()
    assert '"created"' not in outputs[1].getvalue()
    assert (
        WalletNoticeIntent.objects.filter(
            obligation=obligation, purpose=NoticePurpose.OVERDUE
        ).count()
        == 1
    )
    assert (
        WalletNoticeIntent.objects.get(operation=operation, purpose=NoticePurpose.REMINDER).state
        == "SKIPPED"
    )
    obligation.refresh_from_db()
    assert obligation.settled_at is None
    assert amount(Wallet.objects.get(user=user), AccountKind.PERSONAL) == 2


@pytest.mark.usefixtures("serviceflow_db")
def test_overdue_restriction_removes_even_with_an_unpaid_future_obligation(
    monkeypatch, wallet_clock
):
    studio = make_studio()
    first, _ = reserve(monkeypatch, studio, public_session(mature_user()), wallet_clock)
    first_debt = CompensationObligation.objects.get(assessment=cancel(first, studio[2]))
    # Construct the second obligation as a transaction ordered before the first
    # deadline, then record it at the newer cancellation instant.
    wallet_clock[0] = first_debt.due_at - timedelta(hours=1)
    second, _ = reserve(
        monkeypatch,
        studio,
        public_session(mature_user()),
        wallet_clock,
        start=wallet_clock[0] + timedelta(days=3),
    )
    wallet_clock[0] += timedelta(days=2)
    second_debt = CompensationObligation.objects.get(assessment=cancel(second, studio[2]))
    assert second_debt.due_at > now_db()
    tenant = Wallet.objects.get(tenant=studio[0])
    fund(tenant)
    assert settlement(studio, first_debt).status_code == 200
    assert not eligibility.is_restricted(studio[0].pk)
    assert amount(tenant, AccountKind.PAYABLE) == second_debt.amount_tomans
