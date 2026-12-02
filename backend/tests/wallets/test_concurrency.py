from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from uuid import uuid4

import pytest
from apps.wallets import services
from apps.wallets.models import (
    AccountKind,
    CompensationObligation,
    FundingEvidence,
    Wallet,
    WalletOperation,
)
from apps.wallets.policy import now_db
from django.db import ProgrammingError, connection, connections, transaction
from tests.bookings.test_bookings import ROOT, mature_user, post
from tests.tenants.test_tenants_postgresql import account, public_session

from .test_wallets import (
    admission,
    amount,
    cancel,
    fund,
    make_studio,
    reserve,
    settlement,
)

pytestmark = pytest.mark.postgresql


@pytest.fixture
def committed_wallets(django_db_setup, django_db_blocker, wallet_clock):
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test_wallets"
        yield wallet_clock


def race(*callbacks):
    barrier = Barrier(len(callbacks), timeout=5)

    def synchronized(callback):
        try:
            barrier.wait()
            return callback()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(callbacks)) as pool:
        return list(pool.map(synchronized, callbacks))


def owe(studio, clock, monkeypatch):
    customer = mature_user()
    row, _ = reserve(monkeypatch, studio, public_session(customer), clock)
    operation = cancel(row, studio[2])
    return customer, CompensationObligation.objects.get(assessment=operation)


def test_same_settlement_cannot_post_twice(committed_wallets, monkeypatch):
    studio = make_studio()
    customer, obligation = owe(studio, committed_wallets, monkeypatch)
    fund(Wallet.objects.get(tenant=studio[0]))
    key = uuid4()
    result = race(
        lambda: settlement(studio, obligation, key=key),
        lambda: settlement(studio, obligation, key=key),
    )
    assert [item.status_code for item in result] == [200, 200]
    assert result[0].json() == result[1].json()
    assert WalletOperation.objects.filter(kind="SETTLE", source=obligation.pk).count() == 1
    assert amount(Wallet.objects.get(user=customer), AccountKind.PERSONAL) == 10


def test_hold_waits_for_settlement_and_rechecks_after_commit(committed_wallets, monkeypatch):
    studio = make_studio()
    _, obligation = owe(studio, committed_wallets, monkeypatch)
    fund(Wallet.objects.get(tenant=studio[0]))
    customer = public_session(mature_user())
    committed_wallets[0] = obligation.due_at
    start = committed_wallets[0] + timedelta(hours=5)
    settled = Event()
    scanning = Event()

    def close(callback):
        try:
            return callback()
        finally:
            connections.close_all()

    def apply():
        with transaction.atomic():
            response = settlement(studio, obligation)
            assert response.status_code == 200
            settled.set()
            assert scanning.wait(5)
        return response

    def request():
        assert settled.wait(5)
        scanning.set()
        return admission(studio, customer, start)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(close, apply)
        b = pool.submit(close, request)
        assert a.result(timeout=8).status_code == 200
        assert b.result(timeout=8).status_code == 201


def test_hold_waits_for_overdue_assessment_and_rechecks_after_commit(
    committed_wallets, monkeypatch
):
    studio = make_studio()
    row, _ = reserve(monkeypatch, studio, public_session(mature_user()), committed_wallets)
    result = post(studio[2], ROOT + f"{row.pk}/cancel/", revision=row.revision)
    assert result.status_code == 200
    event = row.events.get(kind="provider_cancelled")
    customer = public_session(mature_user())
    committed_wallets[0] = event.recorded_at + timedelta(hours=48)
    start = committed_wallets[0] + timedelta(hours=5)
    assessed = Event()
    scanning = Event()

    def assess():
        try:
            with transaction.atomic():
                services.apply_booking_event(event.pk)
                assessed.set()
                assert scanning.wait(5)
        finally:
            connections.close_all()

    def request():
        try:
            assert assessed.wait(5)
            scanning.set()
            return admission(studio, customer, start)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(assess), pool.submit(request)
        a.result(timeout=8)
        denied = b.result(timeout=8)
    assert denied.status_code == 409
    assert denied.json()["error"]["code"] == "booking_admission_unavailable"


def test_restricted_runtime_role_cannot_mint_or_change_financial_history(committed_wallets):
    wallet = Wallet.objects.get(user=account())
    evidence = FundingEvidence.objects.create(
        reference=uuid4(),
        purpose="TOP_UP",
        method="GATEWAY",
        wallet=wallet,
        amount_tomans=100_000,
        verified_at=now_db(),
    )
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE serviceflow_wallet_runtime")
        cursor.execute(
            "SELECT current_user, pg_has_role(current_user, 'serviceflow_test_wallets', 'MEMBER')"
        )
        assert cursor.fetchone() == ("serviceflow_wallet_runtime", False)
        for sql in (
            "INSERT INTO public.wallets_fundingevidence (reference) VALUES (gen_random_uuid())",
            "UPDATE public.wallets_ledgeraccount SET balance = 999",
            "DELETE FROM public.wallets_walletoperation",
            "TRUNCATE public.wallets_ledgerposting",
            "SELECT public.wallets_apply('TOP_UP', gen_random_uuid(), NULL, NULL, NULL, NULL)",
            "SELECT public.wallets_post_line(gen_random_uuid(), NULL, 'CLEARING', 'D', 1)",
        ):
            with pytest.raises(ProgrammingError) as error, transaction.atomic():
                cursor.execute(sql)
            assert error.value.__cause__.sqlstate == "42501"
        cursor.execute("SELECT public.wallets_top_up(%s)", (evidence.pk,))
        assert cursor.fetchone()[0] is not None
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert amount(wallet, AccountKind.PERSONAL) == 100_000
