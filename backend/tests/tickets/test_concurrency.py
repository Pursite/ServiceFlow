from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.tickets import media
from apps.tickets.models import Ticket, TicketAttachment, TicketEvent
from django.core.files.storage import storages
from django.db import DatabaseError, connection, connections, transaction
from tests.tenants.test_tenants_postgresql import account, public_session

from .support_helpers import assign_fixture, command, site_owner, support_browser
from .test_tickets import post_ticket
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


def test_simultaneous_review_has_one_committed_transition(committed_tickets, settings):
    identifier = post_ticket(public_session(account())).json()["id"]
    owner = site_owner(settings)
    first, actor = support_browser(settings, owner)
    second, _ = support_browser(settings, owner, actor)
    assign_fixture(identifier, actor)
    result = race(
        lambda: command(first, identifier, "review", 1).status_code,
        lambda: command(second, identifier, "review", 1).status_code,
    )
    assert sorted(result) == [200, 412]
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


def test_committed_duplicate_reply_and_manual_close_race(committed_tickets, settings):
    from .support_helpers import message

    customer = account()
    browsers = (public_session(customer), public_session(customer))
    identifier = post_ticket(browsers[0]).json()["id"]
    key = uuid4()
    result = race(
        lambda: message(browsers[0], identifier, "One message", key=key).status_code,
        lambda: message(browsers[1], identifier, "One message", key=key).status_code,
    )
    assert sorted(result) == [200, 201]
    owner = site_owner(settings)
    reviewer, actor = support_browser(settings, owner)
    assign_fixture(identifier, actor)
    first, second = race(
        lambda: message(browsers[0], identifier, "Another message").status_code,
        lambda: command(reviewer, identifier, "close", 1).status_code,
    )
    assert second == 200 and first in (201, 409)
    row = Ticket.objects.get(pk=identifier)
    assert row.status == "CLOSED" and row.events.filter(status="CLOSED").count() == 1
    assert row.messages.count() == (2 if first == 201 else 1)


def test_concurrent_due_workers_save_one_system_close(committed_tickets, settings, monkeypatch):
    from datetime import timedelta

    from apps.tickets import services
    from apps.tickets.policy import now_db

    from .support_helpers import message

    stamp = now_db() - timedelta(hours=4)
    monkeypatch.setattr(services, "now_db", lambda: stamp)
    identifier = post_ticket(public_session(account())).json()["id"]
    owner = site_owner(settings)
    reviewer, actor = support_browser(settings, owner)
    assign_fixture(identifier, actor)
    assert message(reviewer, identifier, "Reply", staff=True).status_code == 201
    monkeypatch.setattr(services, "now_db", now_db)
    result = race(services.close_next, services.close_next)
    assert sorted(result) == [False, True]
    row = Ticket.objects.get(pk=identifier)
    assert row.status == "CLOSED"
    assert row.events.filter(origin="SYSTEM", actor__isnull=True).count() == 1


def test_full_support_elevation_email_code_is_one_time_and_bound(
    committed_tickets, settings, isolated_redis, monkeypatch
):
    import re

    from apps.accounts import support
    from apps.accounts.security import recovery
    from apps.notifications.crypto import decrypt_message
    from apps.notifications.models import NotificationDelivery
    from django.utils import timezone

    from .support_helpers import PASSWORD, SUPPORT

    owner = site_owner(settings)
    settings.PLATFORM_SUPPORT_ENABLED = True
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = True
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.RATE_LIMIT_HMAC_KEY = b"r" * 32
    settings.OTP_HMAC_KEYS = {"test": b"o" * 32}
    settings.OTP_HMAC_ACTIVE_KEY_ID = "test"
    settings.AUTH_DELIVERY_KEYS = {"test": b"a" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "test"
    candidate = User.objects.create_user(
        email=f"{uuid4().hex}@example.invalid", email_verified_at=timezone.now(), password=PASSWORD
    )
    support.set_grant(owner, candidate.pk, "ACTIVE", PASSWORD)
    client, other = (public_session(candidate), public_session(candidate))
    for browser in (client, other):
        browser.handler.enforce_csrf_checks = True

    def headers(browser):
        csrf = browser.get("/api/v1/account/auth/csrf/").json()["csrf_token"]
        return {"HTTP_X_CSRFTOKEN": csrf}

    with isolated_redis("security") as repository:
        monkeypatch.setattr(recovery, "redis_client", lambda _: repository.client)
        assert client.get(SUPPORT + "tickets/").status_code == 403
        assert (
            client.post(
                SUPPORT + "session/start/", {"password": PASSWORD}, content_type="application/json"
            ).status_code
            == 403
        )
        started = client.post(
            SUPPORT + "session/start/",
            {"password": PASSWORD},
            content_type="application/json",
            **headers(client),
        )
        assert started.status_code == 200, started.content
        challenge = started.json()["challenge_id"]
        notice = NotificationDelivery.objects.get(guard_ref=challenge)
        code = re.search(
            r"(?<![0-9])[0-9]{6}(?![0-9])",
            decrypt_message(notice, keys=settings.AUTH_DELIVERY_KEYS).text,
        )[0]
        body = {"challenge_id": challenge, "code": code}
        assert (
            other.post(
                SUPPORT + "session/verify/", body, content_type="application/json", **headers(other)
            ).status_code
            == 400
        )
        verified = client.post(
            SUPPORT + "session/verify/", body, content_type="application/json", **headers(client)
        )
        assert verified.status_code == 200, verified.content
        assert verified.cookies[support.COOKIE]["httponly"]
        assert verified.cookies[support.COOKIE]["path"] == SUPPORT
        assert client.get(SUPPORT + "tickets/").status_code == 200
        assert (
            client.post(
                SUPPORT + "session/verify/",
                body,
                content_type="application/json",
                **headers(client),
            ).status_code
            == 400
        )
        support.set_grant(owner, candidate.pk, "REVOKED", PASSWORD)
        assert client.get(SUPPORT + "tickets/").status_code == 403


def test_extension_races_with_due_worker_at_original_deadline(
    committed_tickets, settings, monkeypatch
):
    from datetime import timedelta
    from threading import local

    from apps.tickets import services
    from apps.tickets.policy import now_db

    from .support_helpers import message
    from .test_conversations import extend

    chosen_time = local()
    initial = now_db() - timedelta(hours=2)
    chosen_time.stamp = initial
    monkeypatch.setattr(services, "now_db", lambda: getattr(chosen_time, "stamp", None) or now_db())
    identifier = post_ticket(public_session(account())).json()["id"]
    owner = site_owner(settings)
    reviewer, actor = support_browser(settings, owner)
    assign_fixture(identifier, actor)
    support_reply = message(reviewer, identifier, "A new deadline", staff=True).json()[
        "ticket_state"
    ]
    baseline = Ticket.objects.get(pk=identifier).auto_close_at

    def close_due():
        chosen_time.stamp = baseline
        return services.close_next()

    extended, closed = race(
        lambda: (
            extend(reviewer, identifier, support_reply["last_support_reply_at"], 24).status_code
        ),
        close_due,
    )
    row = Ticket.objects.get(pk=identifier)
    if closed:
        assert extended == 409 and row.status == "CLOSED"
        assert row.auto_close_at == baseline
    else:
        assert extended == 200 and row.status == "IN_REVIEW"
        assert row.auto_close_at == initial + timedelta(hours=24)


def test_superuser_command_reports_its_own_account_during_another_committed_creation(
    committed_tickets, monkeypatch
):
    from io import StringIO

    from django.core.management import call_command
    from django.db.models.signals import post_save

    from .support_helpers import PASSWORD

    username = f"command-account-{uuid4().hex}"
    alias = "owner_setup"
    monkeypatch.setitem(connections.databases, alias, connections.databases["default"].copy())
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)
    started, other_committed = Event(), Event()
    output = StringIO()
    saved_aliases = []

    def pause_after_save(sender, instance, using, **kwargs):
        if instance.username == username:
            saved_aliases.append(using)
            started.set()
            assert other_committed.wait(timeout=10)

    def invoke_command():
        try:
            call_command(
                "createsuperuser",
                interactive=False,
                database=alias,
                username=username,
                stdout=output,
            )
        finally:
            connections.close_all()

    def create_another():
        try:
            assert started.wait(timeout=10)
            other = User.objects.create_superuser(
                username=f"parallel-account-{uuid4().hex}",
                password=PASSWORD,
            )
            return other.pk
        finally:
            other_committed.set()
            connections.close_all()

    post_save.connect(pause_after_save, sender=User)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            command_result = pool.submit(invoke_command)
            other_result = pool.submit(create_another)
            other_pk = other_result.result(timeout=12)
            command_result.result(timeout=12)
    finally:
        post_save.disconnect(pause_after_save, sender=User)

    created = User.objects.get(username=username)
    assert saved_aliases == [alias]
    assert created.pk < other_pk
    assert f"User ID: {created.pk}\n" in output.getvalue()
    assert output.getvalue().splitlines()[-1] == f"SITE_OWNER_USER_ID={created.pk}"
    assert f"SITE_OWNER_USER_ID={other_pk}" not in output.getvalue()
    assert PASSWORD not in output.getvalue()
