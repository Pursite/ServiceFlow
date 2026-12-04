from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from apps.reports.filters import period_from
from apps.tenants.models import Membership, Role, StaffProfile, Tenant
from django.db import transaction
from tests.bookings.test_bookings import flush_constraints
from tests.tenants.test_tenants_postgresql import account, public_session
from tests.tickets.support_helpers import (
    SUPPORT,
    command,
    message,
    owner_browser,
    site_owner,
    support_browser,
)
from tests.tickets.test_tickets import post_ticket


def test_reporting_boundaries_are_saturday_and_half_open():
    now = datetime(2026, 12, 4, 22, tzinfo=UTC)
    week = period_from({"period": "weekly"}, now)
    assert (week.start, week.end) == (date(2026, 12, 5), date(2026, 12, 12))
    assert week.bounds[0] == datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert week.grain == "day"
    assert period_from({"period": "yearly"}, now).grain == "month"
    for filters in (
        {"period": "custom", "start": "2024-01-01", "end": "2025-01-02"},
        {"period": "weekly", "start": "2026-01-01"},
    ):
        from rest_framework.exceptions import ValidationError

        with pytest.raises(ValidationError):
            period_from(filters, now)


@pytest.fixture
def reporting(serviceflow_db, monkeypatch):
    for target in (
        "apps.reports.api.consume",
        "apps.tickets.conversation_api.services_budget",
        "apps.tickets.api.budget",
    ):
        monkeypatch.setattr(target, lambda *_args, **_kwargs: None)


def tenant_for(owner):
    with transaction.atomic():
        tenant = Tenant.objects.create(name="Synthetic business")
        Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
    return tenant


@pytest.mark.postgresql
def test_customer_provider_tenant_scopes_and_empty_current_wallet(reporting):
    owner, manager, unrelated = account(), account(), account()
    tenant = tenant_for(owner)
    Membership.objects.create(tenant=tenant, user=manager, role=Role.MANAGER)
    provider = Membership.objects.create(tenant=tenant, user=account(), role=Role.EMPLOYEE)
    StaffProfile.objects.create(membership=provider)
    path = f"/api/v1/tenants/{tenant.pk}/reports/"
    response = public_session(owner).get(path)
    assert response.status_code == 200, response.content
    assert response.json()["metrics"]["cancellation_rate"]["basis_points"] is None
    assert response.json()["financial"]["wallet"]["current"]["available_tomans"] == "0"
    assert response["Cache-Control"] == "private, no-store"
    manager_client = public_session(manager)
    assert "financial" not in manager_client.get(path).json()
    assert manager_client.get(path + "history/?kind=wallet").status_code == 403
    assert public_session(unrelated).get(path).status_code == 404
    assert (
        public_session(provider.user)
        .get(f"/api/v1/reports/me/provider/?tenant_id={tenant.pk}")
        .status_code
        == 200
    )
    assert (
        public_session(unrelated)
        .get(f"/api/v1/reports/me/provider/?tenant_id={tenant.pk}")
        .status_code
        == 404
    )
    assert (
        public_session(owner)
        .get("/api/v1/reports/me/customer/?period=weekly&period=yearly")
        .status_code
        == 400
    )
    flush_constraints()


@pytest.mark.postgresql
def test_support_context_is_case_scoped_and_leaves_no_read_records(reporting, settings):
    applicant = public_session(account())
    owner = site_owner(settings)
    first, _ = support_browser(settings, owner)
    second, _ = support_browser(settings, owner)
    ticket = post_ticket(applicant).json()["id"]
    other_ticket = post_ticket(applicant).json()["id"]
    tenant = tenant_for(account())
    context = first.post(
        f"{SUPPORT}tickets/{ticket}/investigation/tenant-context/",
        {"tenant_id": str(tenant.pk), "purpose": "BUSINESS_COMPLAINT"},
        content_type="application/json",
    )
    assert context.status_code == 200, context.content
    header = {"HTTP_X_INVESTIGATION_CONTEXT": context.json()["context"]}
    url = f"{SUPPORT}tickets/{ticket}/investigation/tenant/?purpose=BUSINESS_COMPLAINT"
    assert first.get(url, **header).json()["profile"]["id"] == str(tenant.pk)
    assert second.get(url, **header).status_code == 404
    assert first.get(url.replace(ticket, other_ticket), **header).status_code == 404
    assert (
        first.get(url.replace("BUSINESS_COMPLAINT", "PAYMENT_REVIEW"), **header).status_code == 404
    )
    assert public_session(account()).get(url, **header).status_code == 403
    from apps.accounts.models import SecurityAuditEvent
    from apps.tickets.models import TicketEvent

    previous = (SecurityAuditEvent.objects.count(), TicketEvent.objects.count())
    assert first.get(url, **header).status_code == 200
    assert (
        first.get(
            f"{SUPPORT}tickets/{ticket}/investigation/customer/?purpose=PAYMENT_REVIEW"
        ).status_code
        == 200
    )
    assert (SecurityAuditEvent.objects.count(), TicketEvent.objects.count()) == previous


@pytest.mark.postgresql
def test_performance_uses_original_replies_and_manual_actor(reporting, settings):
    applicant = public_session(account())
    owner = site_owner(settings)
    first, member = support_browser(settings, owner)
    second, other = support_browser(settings, owner)
    ticket = post_ticket(applicant).json()["id"]
    assert message(first, ticket, "First response", staff=True).status_code == 201
    assert message(applicant, ticket, "Customer message").status_code == 201
    assert message(second, ticket, "Follow-up", staff=True).status_code == 201
    key = uuid4()
    assert message(second, ticket, "Again", key=key, staff=True).status_code == 201
    assert message(second, ticket, "Again", key=key, staff=True).status_code == 200
    assert command(second, ticket, "close", 2).status_code == 200
    admin = owner_browser(owner)
    summary = admin.get("/api/v1/owner/support/performance/").json()["results"]
    lookup = {row["support_member_id"]: row for row in summary}
    assert (lookup[member.pk]["first_responses"], lookup[member.pk]["replies"]) == (1, 1)
    assert (
        lookup[other.pk]["first_responses"],
        lookup[other.pk]["manual_closures"],
        lookup[other.pk]["replies"],
        lookup[other.pk]["answered_tickets"],
    ) == (0, 1, 2, 1)
    detail_url = f"/api/v1/owner/support/history/{ticket}/conversation/"
    detail = admin.get(detail_url)
    assert detail.status_code == 200, detail.content
    assert detail.json()["ticket"]["closing_actor_id"] == other.pk
    assert detail.json()["ticket"]["closure_reason"] == "MANUAL"
    assert {row["body"] for row in detail.json()["results"]} == {
        "First response",
        "Customer message",
        "Follow-up",
        "Again",
    }
    own = first.get(f"{SUPPORT}performance/me/history/{ticket}/conversation/")
    assert {row["body"] for row in own.json()["results"]} == {"First response", "Customer message"}
    assert first.get(detail_url).status_code == 403
    assert admin.post(detail_url, {}).status_code == 405
    flush_constraints()


@pytest.mark.postgresql
def test_rollup_counts_equal_amounts_and_scoped_appointments(
    reporting, monkeypatch, settings, django_assert_max_num_queries
):
    from apps.bookings.models import Booking
    from apps.payments.models import PaymentIntent
    from apps.reports.financial import _rollup
    from apps.wallets.models import Wallet
    from django.utils import timezone
    from tests.bookings.test_bookings import FIRST, hold, mature_user, verify_deposit, workspace
    from tests.bookings.test_bookings import api as bookings_api
    from tests.bookings.test_bookings import services as booking_services

    settings.BOOKINGS_PREVIEW_HOLDS = True
    monkeypatch.setattr(bookings_api, "require_budget_for", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("apps.scheduling.rate_limits.require_budget", lambda *_args: None)
    from tests.bookings.test_bookings import NOW

    monkeypatch.setattr(booking_services, "now_db", lambda: NOW)
    tenant, _, provider_browser, offering, endpoint = workspace()
    payer = mature_user()
    browser = public_session(payer)
    ordered = [{"id": offering["id"], "configuration_revision": offering["configuration_revision"]}]
    booking = hold(browser, endpoint, ordered, FIRST)
    verify_deposit(booking, monkeypatch)
    response = browser.get("/api/v1/reports/me/customer/?period=monthly&anchor=2031-12-01")
    assert response.status_code == 200, response.content
    assert response.json()["metrics"]["confirmed"] == 1
    assert sum(point["count"] for point in response.json()["series"]["bookings"]) == 1
    with django_assert_max_num_queries(22):
        tenant_report = provider_browser.get(
            f"/api/v1/tenants/{tenant.pk}/reports/?anchor=2031-12-01"
        )
    assert tenant_report.status_code == 200, tenant_report.content
    assert tenant_report.json()["breakdowns"]["services"] == [
        {
            "id": str(Booking.objects.get(pk=booking.pk).items.get().service_id),
            "label": "Synthetic service",
            "count": 1,
        }
    ]
    assert tenant_report.json()["financial"]["payments"]["verified"] == []
    wallet = Wallet.objects.get(user=payer)
    for _ in range(2):
        PaymentIntent.objects.create(
            payer=payer,
            wallet=wallet,
            purpose="PERSONAL_TOP_UP",
            amount_tomans=100_000,
            terms_version=1,
            locale="en",
            created_at=timezone.now(),
            correlation_id=uuid4(),
        )
    assert _rollup(PaymentIntent.objects.filter(wallet=wallet), ("purpose",), "amount_tomans") == [
        {"group": ["PERSONAL_TOP_UP"], "count": 2, "amount_tomans": "200000"}
    ]
    flush_constraints()
