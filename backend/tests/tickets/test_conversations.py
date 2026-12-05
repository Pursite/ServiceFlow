from datetime import timedelta
from uuid import uuid4

import pytest
from apps.tickets import services
from apps.tickets.models import Ticket, TicketMessage
from django.core.management import call_command
from django.db import IntegrityError, transaction
from tests.bookings.test_bookings import flush_constraints
from tests.tenants.test_tenants_postgresql import account, public_session

from .support_helpers import (
    SUPPORT,
    assign_fixture,
    assignment_header,
    command,
    message,
    owner_browser,
    site_owner,
    support_browser,
)
from .test_tickets import API, post_ticket

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")]


def test_customer_activity_does_not_start_or_extend_support_window(settings):
    customer = public_session(account())
    support, actor = support_browser(settings)
    identifier = post_ticket(customer).json()["id"]
    assign_fixture(identifier, actor)
    assert message(customer, identifier, "بله").status_code == 201
    assert command(support, identifier, "review", 1).status_code == 200
    assert customer.get(f"{API}{identifier}/").json()["auto_close_at"] is None
    key = uuid4()
    initial = message(support, identifier, "Yes", staff=True, key=key)
    assert initial.status_code == 201, initial.content
    row = Ticket.objects.get(pk=identifier)
    assert row.auto_close_at - row.last_support_reply_at == timedelta(hours=3)
    assert row.messages.get(author_role="SUPPORT").author == actor
    assert message(customer, identifier, "می‌روم\nYes").status_code == 201
    row.refresh_from_db()
    assert (
        row.auto_close_at.isoformat().replace("+00:00", "Z")
        == initial.json()["ticket_state"]["auto_close_at"]
    )
    assert row.last_message_at > row.last_support_reply_at
    assert message(support, identifier, "Yes", staff=True, key=key).status_code == 200
    assert message(support, identifier, "Changed", staff=True, key=key).status_code == 409
    assert row.messages.count() == 3
    assert public_session(account()).get(f"{API}{identifier}/messages/").status_code == 404
    assert len(customer.get(f"{API}{identifier}/messages/").json()["results"]) == 3
    flush_constraints()
    for change in (
        lambda: TicketMessage.objects.filter(ticket=row).update(body="replacement"),
        lambda: TicketMessage.objects.filter(ticket=row).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()


@pytest.mark.parametrize("body", ["", " \n ", "\u200c\u200d", "\x00A", "A\u202eB", "A" * 3001])
def test_reply_plain_text_validation_rejects_empty_invisible_and_invalid(body):
    customer = public_session(account())
    identifier = post_ticket(customer).json()["id"]
    assert message(customer, identifier, body).status_code == 400
    assert not TicketMessage.objects.filter(ticket_id=identifier).exists()


def extend(browser, identifier, stamp, hours, *, owner=False):
    base = "/api/v1/owner/" if owner else SUPPORT
    return browser.post(
        f"{base}tickets/{identifier}/deadline/",
        {"hours": hours, "support_reply_at": stamp},
        content_type="application/json",
        **({} if owner else assignment_header(identifier)),
    )


def test_extension_is_absolute_owner_supported_and_new_reply_resets(settings):
    customer = public_session(account())
    owner = site_owner(settings)
    support, actor = support_browser(settings, owner)
    identifier = post_ticket(customer).json()["id"]
    assign_fixture(identifier, actor)
    result = message(support, identifier, "Hi", staff=True).json()["ticket_state"]
    stamp = result["last_support_reply_at"]
    assert extend(support, identifier, stamp, 2).status_code == 400
    assert extend(support, identifier, stamp, 25).status_code == 400
    assert extend(support, identifier, stamp, "12").status_code == 400
    assert extend(support, identifier, stamp, 3).status_code == 200
    assert extend(support, identifier, stamp, 12).json()["timeout_hours"] == 12
    assert extend(support, identifier, stamp, 4).status_code == 409
    assert (
        extend(owner_browser(owner), identifier, stamp, 24, owner=True).json()["timeout_hours"]
        == 24
    )
    assert extend(support, identifier, stamp, 24).status_code == 200
    row = Ticket.objects.get(pk=identifier)
    assert row.auto_close_at - row.last_support_reply_at == timedelta(hours=24)
    assert message(customer, identifier, "<b>متن</b>").status_code == 201
    assert (
        message(support, identifier, "New window", staff=True).json()["ticket_state"][
            "timeout_hours"
        ]
        == 3
    )
    assert extend(support, identifier, stamp, 24).status_code == 412
    flush_constraints()


def test_expiry_equality_replay_and_committed_system_close(settings, monkeypatch):
    customer = public_session(account())
    support, actor = support_browser(settings)
    identifier = post_ticket(customer).json()["id"]
    assign_fixture(identifier, actor)
    key = uuid4()
    assert message(support, identifier, "Reply", staff=True, key=key).status_code == 201
    row = Ticket.objects.get(pk=identifier)
    monkeypatch.setattr(services, "now_db", lambda: row.auto_close_at)
    monkeypatch.setattr("apps.tickets.api.now_db", lambda: row.auto_close_at)
    detail = customer.get(f"{API}{identifier}/").json()
    assert detail["status"] == "CLOSED" and detail["closure_reason"] == "INACTIVITY"
    assert Ticket.objects.get(pk=identifier).status == "IN_REVIEW"
    assert message(support, identifier, "Reply", staff=True, key=key).status_code == 200
    assert row.events.count() == 2
    assert message(customer, identifier, "Late").status_code == 409
    event = row.events.get(status="CLOSED")
    assert (
        event.origin == "SYSTEM"
        and event.actor_id is None
        and event.occurred_at == row.auto_close_at
    )
    assert extend(support, identifier, detail["last_support_reply_at"], 24).status_code == 409
    call_command("maintain_tickets", limit=1)
    assert row.events.count() == 3
    flush_constraints()


def test_open_ticket_manual_close_has_human_actor_and_no_deadline(settings):
    customer = public_session(account())
    support, actor = support_browser(settings)
    identifier = post_ticket(customer).json()["id"]
    assign_fixture(identifier, actor)
    assert command(support, identifier, "close", 1).status_code == 200
    row = Ticket.objects.get(pk=identifier)
    assert (row.status, row.revision, row.auto_close_at) == ("CLOSED", 2, None)
    assert row.events.get(revision=2).actor_id == actor.pk
    flush_constraints()
