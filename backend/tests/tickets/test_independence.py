from datetime import timedelta
from uuid import uuid4

import pytest
from apps.bookings import api as bookings_api
from apps.bookings import services as bookings
from apps.payments.models import PaymentIntent, Purpose
from apps.tickets.models import Category, Ticket
from apps.wallets import eligibility
from apps.wallets.models import CompensationObligation, DepositReservation, Wallet
from apps.wallets.policy import now_db
from django.db import connection
from psycopg import sql
from tests.bookings.test_bookings import flush_constraints, mature_user
from tests.tenants.test_tenants_postgresql import public_session
from tests.wallets.test_wallets import cancel, fund, make_studio, reserve

from .support_helpers import SUPPORT, command, message, support_browser
from .test_tickets import API, post_ticket
from .test_unit import upload

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")]


def snapshot():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND "
            "split_part(tablename, '_', 1) IN ('bookings', 'notifications', 'payments', 'tenants', 'wallets') "
            "ORDER BY tablename"
        )
        tables = [name for (name,) in cursor.fetchall()]
        result = {}
        for table in tables:
            cursor.execute(
                sql.SQL("SELECT to_jsonb(row)::text FROM {} row ORDER BY 1").format(
                    sql.Identifier(table)
                )
            )
            result[table] = cursor.fetchall()
        return result


@pytest.mark.parametrize("category", Category.values)
def test_informational_reports_preserve_live_financial_state(
    category, monkeypatch, settings, ticket_media
):
    stamp = [now_db().replace(hour=4, minute=0, second=0, microsecond=0) - timedelta(days=4)]
    settings.BOOKINGS_PREVIEW_HOLDS = True
    monkeypatch.setattr(bookings, "now_db", lambda: stamp[0])
    monkeypatch.setattr(bookings_api, "require_budget_for", lambda *_a, **_kw: None)
    monkeypatch.setattr("apps.scheduling.rate_limits.require_budget", lambda *_a, **_kw: None)

    studio = make_studio()
    customer = mature_user()
    browser = public_session(customer)
    fund(Wallet.objects.get(user=customer))
    first, _ = reserve(monkeypatch, studio, browser, stamp)
    cancel(first, studio[2])
    held, _ = reserve(monkeypatch, studio, browser, stamp, start=stamp[0] + timedelta(hours=4))
    PaymentIntent.objects.create(
        payer=customer,
        wallet=Wallet.objects.get(user=customer),
        purpose=Purpose.PERSONAL_TOP_UP,
        amount_tomans=100_000,
        terms_version=1,
        locale="en",
        created_at=now_db(),
        correlation_id=uuid4(),
    )
    assert DepositReservation.objects.filter(booking=held).exists()
    assert CompensationObligation.objects.exists()
    assert eligibility.is_restricted(studio[0].pk, now=now_db())
    support, actor = support_browser(settings)
    flush_constraints()
    before = snapshot()

    response = post_ticket(browser, category=category, image=upload())
    assert response.status_code == 201
    result = response.json()
    assert browser.get(API + result["id"] + "/").status_code == 200
    assert browser.get(result["attachment"]["url"]).status_code == 200
    identifier = result["id"]
    from apps.tickets.assignment import assign_next

    assert assign_next(identifier)
    assert Ticket.objects.get(pk=identifier).assigned_grant_id == actor.pk
    assert command(support, identifier, "review", 1).status_code == 200
    assert message(browser, identifier, "Thanks.").status_code == 201
    assert message(support, identifier, "Please check your history.", staff=True).status_code == 201
    case = SUPPORT + f"tickets/{identifier}/investigation/customer/?purpose=PAYMENT_REVIEW"
    assert support.get(case).status_code == 200
    assert support.get(SUPPORT + "workspace/").status_code == 200
    detail = browser.get(API + identifier + "/").json()
    assert (
        browser.post(
            API + identifier + "/acknowledge/",
            {"snapshot": detail["acknowledgment"]},
            content_type="application/json",
        ).status_code
        == 204
    )
    assert browser.get("/api/v1/reports/me/customer/").status_code == 200
    assert command(support, identifier, "close", 2).status_code == 200
    flush_constraints()
    assert snapshot() == before
    assert eligibility.is_restricted(studio[0].pk, now=now_db())
