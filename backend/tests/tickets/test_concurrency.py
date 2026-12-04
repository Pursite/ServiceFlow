from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.accounts.services.errors import AccountError
from apps.tickets import media, services
from apps.tickets.models import Ticket, TicketAttachment, TicketEvent
from django.core.files.storage import storages
from django.db import DatabaseError, connection, connections, transaction
from tests.tenants.test_tenants_postgresql import account, public_session

from .test_tickets import post_ticket, staff
from .test_unit import upload

pytestmark = pytest.mark.postgresql


@pytest.fixture
def committed_tickets(django_db_setup, django_db_blocker, ticket_budgets, ticket_media):
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test_tickets"
        yield ticket_media


def race(first, second):
    barrier = Barrier(2, timeout=10)

    def invoke(action):
        try:
            barrier.wait()
            return action()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(invoke, (first, second)))


def test_same_key_has_one_committed_ticket_attachment_and_event(committed_tickets):
    user = account()
    browsers = (public_session(user), public_session(user))
    key = uuid4()

    def submit(browser):
        response = post_ticket(browser, key=key, image=upload())
        return response.status_code, response.json()

    results = race(lambda: submit(browsers[0]), lambda: submit(browsers[1]))
    assert sorted(result[0] for result in results) == [200, 201], results
    assert results[0][1] == results[1][1]
    row = Ticket.objects.get(submission_key=key)
    assert TicketEvent.objects.filter(ticket=row).count() == 1
    assert TicketAttachment.objects.filter(ticket=row).count() == 1
    media.maintain(10)
    assert [path.name for path in committed_tickets.iterdir()] == [row.attachment.storage_key]


def test_simultaneous_review_has_one_committed_transition(committed_tickets):
    identifier = post_ticket(public_session(account())).json()["id"]
    actors = [staff("view_ticket", "review_ticket"), staff("view_ticket", "review_ticket")]

    def review(actor):
        actor = User.objects.get(pk=actor.pk)
        try:
            services.transition(actor, identifier, revision=1, action="review")
        except AccountError as failure:
            return failure.status
        return 200

    assert sorted(race(lambda: review(actors[0]), lambda: review(actors[1]))) == [200, 412]
    assert Ticket.objects.get(pk=identifier).revision == 2
    assert TicketEvent.objects.filter(ticket_id=identifier).count() == 2


def test_reclaimed_reservation_cannot_be_attached(committed_tickets, monkeypatch):
    customer = account()
    client = public_session(customer)
    identifier = media.stage(customer.pk, b"detached", (10, 10))
    media.reclaim_soon(identifier)
    entered = Event()
    finalized = Event()
    delete = storages["ticket_media"].delete

    def reclaim(name):
        entered.set()
        assert finalized.wait(timeout=10)
        delete(name)

    monkeypatch.setattr(storages["ticket_media"], "delete", reclaim)

    def staged(*_args):
        assert entered.wait(timeout=10)
        finalized.set()
        return identifier

    monkeypatch.setattr(media, "stage", staged)
    cleanup, result = race(media.clean_one, lambda: post_ticket(client, image=upload()).status_code)
    assert (cleanup, result) == (True, 503)
    assert not Ticket.objects.filter(submitted_by=customer).exists()
    assert not TicketAttachment.objects.filter(pk=identifier).exists()
    assert list(committed_tickets.iterdir()) == []


def test_runtime_role_cannot_remove_history_or_guarded_content(committed_tickets):
    identifier = post_ticket(public_session(account())).json()["id"]
    for statement, state in (
        ("UPDATE public.tickets_ticket SET description = 'invalid rewrite' WHERE id = %s", "23514"),
        ("DELETE FROM public.tickets_ticketevent WHERE ticket_id = %s", "42501"),
        ("TRUNCATE public.tickets_ticketattachment", "42501"),
    ):
        with pytest.raises(DatabaseError) as failure, transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE serviceflow_ticket_runtime")
                cursor.execute(statement, [identifier] if "%s" in statement else [])
        assert failure.value.__cause__.sqlstate == state
    assert TicketEvent.objects.filter(ticket_id=identifier).count() == 1
