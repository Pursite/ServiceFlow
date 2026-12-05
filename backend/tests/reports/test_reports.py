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
    assign_fixture,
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
    first, assigned = support_browser(settings, owner)
    second, _ = support_browser(settings, owner)
    ticket = post_ticket(applicant).json()["id"]
    other_ticket = post_ticket(applicant).json()["id"]
    assign_fixture(ticket, assigned)
    assign_fixture(other_ticket, assigned)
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
    assign_fixture(ticket, member)
    assert message(first, ticket, "First response", staff=True).status_code == 201
    assert message(applicant, ticket, "Customer message").status_code == 201
    assign_fixture(ticket, other)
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
    history = admin.get("/api/v1/owner/support/history/", {"status": "CLOSED"})
    assert history.status_code == 200
    row = history.json()["results"][0]
    assert (row["id"], row["status"], row["closure_reason"]) == (ticket, "CLOSED", "MANUAL")
    detail_url = f"/api/v1/owner/support/history/{ticket}/conversation/"
    detail = admin.get(detail_url)
    assert detail.status_code == 200, detail.content
    assert detail.json()["ticket"]["closing_actor_id"] == other.pk
    assert detail.json()["ticket"]["closure_reason"] == "MANUAL"
    assert row["closed_at"] == detail.json()["ticket"]["closed_at"]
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


@pytest.mark.postgresql
def test_effective_closure_is_consistent_across_reads_before_and_after_maintenance(
    reporting, monkeypatch, settings
):
    from datetime import timedelta

    from apps.accounts.models import SecurityAuditEvent
    from apps.scheduling.engine import TEHRAN
    from apps.tickets import services
    from apps.tickets.models import Ticket, TicketEvent
    from tests.tickets.test_conversations import extend

    applicant = public_session(account())
    owner = site_owner(settings)
    reviewer, assigned = support_browser(settings, owner)
    admin = owner_browser(owner)
    identifiers = [post_ticket(applicant).json()["id"] for _ in range(3)]
    elapsed, extended, unanswered = identifiers
    for identifier in identifiers:
        assign_fixture(identifier, assigned)
    assert message(reviewer, elapsed, "First response", staff=True).status_code == 201
    extension = message(reviewer, extended, "Support is looking into this", staff=True)
    assert extension.status_code == 201
    assert (
        extend(
            reviewer,
            extended,
            extension.json()["ticket_state"]["last_support_reply_at"],
            24,
        ).status_code
        == 200
    )
    assert command(reviewer, unanswered, "review", 1).status_code == 200
    ticket = Ticket.objects.get(pk=elapsed)
    deadline = ticket.auto_close_at
    day = ticket.created_at.astimezone(TEHRAN).date()
    period = {
        "period": "custom",
        "start": day.isoformat(),
        "end": (day + timedelta(days=3)).isoformat(),
    }
    projected_at = deadline - timedelta(microseconds=1)

    def evaluation_time():
        return projected_at

    for reader in (
        "apps.reports.performance",
        "apps.reports.support",
        "apps.tickets.api",
        "apps.tickets.conversation_api",
        "apps.tickets.policy",
    ):
        monkeypatch.setattr(f"{reader}.now_db", evaluation_time)

    owner_path = "/api/v1/owner/support/history/"
    self_path = f"{SUPPORT}performance/me/history/"
    queue_path = f"{SUPPORT}tickets/"
    investigation = f"{SUPPORT}tickets/{elapsed}/investigation/customer/records/tickets/"

    def history(browser, path, status, *, date_basis="reply"):
        response = browser.get(path, {**period, "status": status, "date_basis": date_basis})
        assert response.status_code == 200, response.content
        assert response["Cache-Control"] == "private, no-store"
        assert datetime.fromisoformat(response.json()["evaluated_at"]) == projected_at
        return {row["id"]: row for row in response.json()["results"]}

    event_count = TicketEvent.objects.count()
    audit_count = SecurityAuditEvent.objects.count()
    for browser, path in ((admin, owner_path), (reviewer, self_path)):
        assert history(browser, path, "CLOSED") == {}
        active = history(browser, path, "IN_REVIEW")
        assert set(active) == {elapsed, extended}
        assert active[elapsed]["status"] == "IN_REVIEW" and active[elapsed]["closed_at"] is None

    projected_at = deadline
    for browser, path in ((admin, owner_path), (reviewer, self_path)):
        assert set(history(browser, path, "IN_REVIEW")) == {extended}
        closed = history(browser, path, "CLOSED", date_basis="closed")
        assert set(closed) == {elapsed}
        assert closed[elapsed]["status"] == "CLOSED"
        assert closed[elapsed]["closure_reason"] == "INACTIVITY"
        assert datetime.fromisoformat(closed[elapsed]["closed_at"]) == deadline
        detail = browser.get(
            f"{path}{elapsed}/conversation/",
            {**period, "status": "CLOSED", "date_basis": "closed"},
        ).json()["ticket"]
        assert datetime.fromisoformat(detail["closed_at"]) == deadline
        assert detail["status"] == "CLOSED" and detail["closure_reason"] == "INACTIVITY"

    queue = reviewer.get(queue_path, {"status": "CLOSED"}).json()["results"]
    assert {row["id"]: row["status"] for row in queue} == {elapsed: "CLOSED"}
    for requester, path in (
        (applicant, f"/api/v1/tickets/{elapsed}/"),
        (reviewer, f"{SUPPORT}tickets/{elapsed}/"),
    ):
        detail = requester.get(path).json()
        assert detail["status"] == "CLOSED"
        assert datetime.fromisoformat(detail["closed_at"]) == deadline
        assert not detail["can_reply"]
    assert reviewer.get(investigation, {"purpose": "ACCOUNT_REVIEW"}).status_code == 404
    active_case = investigation.replace(elapsed, extended)
    records = reviewer.get(active_case, {"purpose": "ACCOUNT_REVIEW"}).json()["results"]
    assert {row["id"]: row["status"] for row in records} == {
        elapsed: "CLOSED",
        extended: "IN_REVIEW",
        unanswered: "IN_REVIEW",
    }
    ticket.refresh_from_db()
    assert ticket.status == "IN_REVIEW"
    assert Ticket.objects.get(pk=unanswered).auto_close_at is None
    assert TicketEvent.objects.count() == event_count
    assert SecurityAuditEvent.objects.count() == audit_count

    projected_at = deadline + timedelta(minutes=5)
    monkeypatch.setattr(services, "now_db", evaluation_time)
    assert services.close_next()
    assert not services.close_next()
    event = ticket.events.get(status="CLOSED")
    assert event.occurred_at == projected_at and event.origin == "SYSTEM"
    assert TicketEvent.objects.count() == event_count + 1
    persisted = history(admin, owner_path, "CLOSED", date_basis="closed")[elapsed]
    assert datetime.fromisoformat(persisted["closed_at"]) == deadline
    assert persisted["closure_reason"] == "INACTIVITY"
    flush_constraints()


@pytest.mark.postgresql
@pytest.mark.parametrize(
    "invalid", ["signature", "session", "expired_session", "expired_context", "grant"]
)
def test_investigation_context_expires_and_cannot_be_substituted(
    reporting, settings, monkeypatch, invalid
):
    from datetime import timedelta

    from apps.accounts import support
    from apps.reports import support as investigation
    from django.contrib.sessions.models import Session
    from django.core import signing
    from django.utils import timezone
    from tests.tickets.support_helpers import PASSWORD

    applicant = public_session(account())
    owner = site_owner(settings)
    reviewer, actor = support_browser(settings, owner)
    ticket = post_ticket(applicant).json()["id"]
    assign_fixture(ticket, actor)
    tenant = tenant_for(account())
    target = f"{SUPPORT}tickets/{ticket}/investigation/tenant/"
    context = reviewer.post(
        f"{SUPPORT}tickets/{ticket}/investigation/tenant-context/",
        {"tenant_id": str(tenant.pk), "purpose": "BUSINESS_COMPLAINT"},
        content_type="application/json",
    )
    assert context.status_code == 200, context.content
    token = context.json()["context"]
    headers = {"HTTP_X_INVESTIGATION_CONTEXT": token}
    query = {"purpose": "BUSINESS_COMPLAINT"}
    accepted = reviewer.get(target, query, **headers)
    assert accepted.status_code == 200 and accepted["Cache-Control"] == "private, no-store"
    assert accepted.json()["profile"]["id"] == str(tenant.pk)
    assert set(accepted.json()["profile"]["owner"]) == {
        "account_id",
        "first_name",
        "last_name",
        "email",
        "phone_number",
        "email_verified",
        "phone_verified",
        "active",
        "retired",
        "city",
        "region",
    }
    assert (
        reviewer.post(target, {"wallet": "100"}, content_type="application/json").status_code == 405
    )

    expected = 404
    if invalid == "signature":
        payload = signing.loads(token, salt=investigation.SALT)
        payload["tenant"] = str(tenant_for(account()).pk)
        modified = signing.dumps(payload, salt=investigation.SALT)
        headers["HTTP_X_INVESTIGATION_CONTEXT"] = (
            modified.rsplit(":", 1)[0] + ":" + token.rsplit(":", 1)[1]
        )
    elif invalid == "session":
        reviewer, _ = support_browser(settings, owner, actor)
    elif invalid == "expired_session":
        key = reviewer.cookies[support.COOKIE].value
        Session.objects.filter(pk=key).update(expire_date=timezone.now() - timedelta(seconds=1))
        expected = 403
    elif invalid == "expired_context":
        issued_at = signing.time.time()
        monkeypatch.setattr(signing.time, "time", lambda: issued_at + 901)
    else:
        support.set_grant(owner, actor.pk, "REVOKED", PASSWORD)
        assert reviewer.get(target, query, **headers).status_code == 403
        reviewer, _ = support_browser(settings, owner, actor)
        assign_fixture(ticket, actor)

    denied = reviewer.get(target, query, **headers)
    assert denied.status_code == expected, denied.content
    assert denied["Cache-Control"] == "private, no-store"
