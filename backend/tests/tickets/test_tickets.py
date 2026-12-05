from datetime import timedelta
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.tickets import media, services
from apps.tickets.models import Ticket, TicketAttachment, TicketEvent
from apps.tickets.policy import now_db
from django.contrib.auth.models import Permission
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client
from tests.bookings.test_bookings import flush_constraints
from tests.tenants.test_tenants_postgresql import account, public_session

from .support_helpers import (
    PASSWORD,
    SUPPORT,
    assign_fixture,
    command,
    owner_browser,
    site_owner,
    support_browser,
)
from .test_unit import TEXT, upload

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")]
API = "/api/v1/tickets/"
ADMIN = "/admin/tickets/ticket/"


def staff(*permissions):
    actor = User.objects.create(username=f"support-{uuid4().hex}", is_staff=True)
    actor.user_permissions.add(
        *Permission.objects.filter(content_type__app_label="tickets", codename__in=permissions)
    )
    return actor


def post_ticket(client, *, key=None, **fields):
    data = {"category": "TECHNICAL", "description": TEXT, **fields}
    return client.post(API, data, HTTP_IDEMPOTENCY_KEY=str(key or uuid4()))


def test_submission_authentication_assurance_and_csrf():
    assert post_ticket(Client()).json()["error"]["code"] == "authentication_required"
    user = account()
    client = Client()
    client.force_login(user)
    assert post_ticket(client).status_code == 403
    client = public_session(user)
    client.handler.enforce_csrf_checks = True
    assert post_ticket(client).json()["error"]["code"] == "csrf_failed"
    csrf = client.get("/api/v1/account/auth/csrf/").json()["csrf_token"]
    assert (
        client.post(
            API,
            {"category": "OTHER", "description": TEXT},
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            HTTP_X_CSRFTOKEN=csrf,
        ).status_code
        == 201
    )


def test_only_owner_can_read_ticket_and_stream_image(ticket_media):
    client = public_session(account())
    response = post_ticket(client, image=upload())
    assert response.status_code == 201, response.content
    payload = response.json()
    assert payload["status"] == "OPEN" and set(payload) == {
        "id",
        "category",
        "description",
        "status",
        "created_at",
        "updated_at",
        "attachment",
    }
    assert payload["attachment"]["content_type"] == "image/webp"
    assert Ticket.objects.get(pk=payload["id"]).revision == 1
    assert client.get(API + "me/").json()["results"] == [payload | {"unread": False}]
    detail = client.get(API + payload["id"] + "/").json()
    assert {key: detail[key] for key in payload} == payload
    assert detail["auto_close_at"] is None and detail["can_reply"]
    image_path = payload["attachment"]["url"]
    image = client.get(image_path, HTTP_ACCEPT="image/webp")
    assert image.status_code == 200 and image["Content-Type"] == "image/webp"
    assert image["X-Content-Type-Options"] == "nosniff" and "no-store" in image["Cache-Control"]
    assert b"WEBP" in b"".join(image.streaming_content)[:12]
    assert len(list(ticket_media.iterdir())) == 1
    other = public_session(account())
    assert other.get(API + "me/").json()["results"] == []
    assert other.get(API + payload["id"] + "/").status_code == 404
    assert other.get(image_path).status_code == 404
    assert Client().get(image_path).status_code == 403
    assert TicketEvent.objects.get(ticket_id=payload["id"]).correlation_id.hex == response[
        "X-Request-ID"
    ].replace("-", "")
    flush_constraints()


@pytest.mark.parametrize("field", ["submitted_by", "status", "reviewer", "updated_at"])
def test_strict_input_never_echoes_unknown_field(field):
    client = public_session(account())
    response = post_ticket(client, **{field: "synthetic private content"})
    assert response.status_code == 400
    assert b"synthetic private content" not in response.content
    assert not Ticket.objects.exists()


def test_duplicate_parts_and_unsupported_body_rejected():
    client = public_session(account())
    assert (
        post_ticket(client, category=["OTHER", "TECHNICAL"]).json()["error"]["fields"][
            "non_field_errors"
        ][0]["code"]
        == "duplicate_parameter"
    )
    assert (
        client.post(API, {"description": TEXT}, content_type="application/json").status_code == 415
    )


def test_idempotent_replays_use_current_state_and_retained_hmac(ticket_media, settings):
    settings.TICKETS_FINGERPRINT_KEYS = {"old": b"A" * 32, "new": b"B" * 32}
    settings.TICKETS_FINGERPRINT_ACTIVE_KEY_ID = "old"
    client = public_session(account())
    key = uuid4()
    first = post_ticket(client, key=key, image=upload()).json()
    reviewer, actor = support_browser(settings)
    assign_fixture(first["id"], actor)
    assert command(reviewer, first["id"], "review", 1).status_code == 200
    settings.TICKETS_FINGERPRINT_ACTIVE_KEY_ID = "new"
    replay = post_ticket(client, key=key, image=upload())
    assert replay.status_code == 200 and replay.json()["id"] == first["id"]
    assert replay.json()["status"] == "IN_REVIEW" and len(list(ticket_media.iterdir())) == 1
    assert post_ticket(client, key=key, description=TEXT + " Changed.").status_code == 409
    assert post_ticket(client, image=upload()).status_code == 201
    settings.TICKETS_FINGERPRINT_KEYS = {"new": b"B" * 32}
    assert post_ticket(client, key=key, image=upload()).status_code == 503


def test_cursor_is_bounded_and_stable():
    client = public_session(account())
    identifiers = [post_ticket(client).json()["id"] for _ in range(26)]
    first = client.get(API + "me/").json()
    assert [row["id"] for row in first["results"]] == identifiers[::-1][:25]
    second = client.get(first["next"]).json()
    assert [row["id"] for row in second["results"]] == identifiers[:1]
    assert client.get(second["previous"]).json()["results"] == first["results"]
    assert client.get(API + "me/?cursor=*&cursor=?").status_code == 400
    assert client.get(API + "me/?cursor=" + "X" * 257).status_code == 400


def test_staff_permissions_revision_and_retirement(ticket_media, settings):
    from apps.accounts.support import set_grant

    owner = site_owner(settings)
    user = account()
    client = public_session(user)
    response = post_ticket(client, description=TEXT + "<script>alert(1)</script>", image=upload())
    identifier = response.json()["id"]
    detail = ADMIN + identifier + "/change/"
    ordinary = owner_browser(staff("view_ticket", "view_ticket_attachment", "review_ticket"))
    assert ordinary.get(detail).status_code == 302
    assert ordinary.get(ADMIN + identifier + "/attachment/").status_code == 302
    admin = owner_browser(owner)
    view = admin.get(detail)
    assert view.status_code == 200 and b"&lt;script&gt;" in view.content
    assert admin.get(ADMIN).status_code == 200
    assert admin.get(ADMIN + identifier + "/attachment/").status_code == 200
    assert admin.post(detail, {"action": "review", "revision": 1}).status_code == 403
    reviewer, first_actor = support_browser(settings, owner)
    closer, closing_actor = support_browser(settings, owner)
    assign_fixture(identifier, first_actor)
    assert reviewer.get(detail).status_code == 302
    assert command(reviewer, identifier, "review", 1).status_code == 200
    assert command(reviewer, identifier, "review", 1).status_code == 412
    assert command(closer, identifier, "close", 2).status_code == 404
    assign_fixture(identifier, closing_actor)
    closer.handler.enforce_csrf_checks = True
    assert command(closer, identifier, "close", 2).status_code == 403
    closer.handler.enforce_csrf_checks = False
    assert command(closer, identifier, "close", 2).status_code == 200
    assert list(
        TicketEvent.objects.filter(ticket_id=identifier)
        .order_by("revision")
        .values_list("actor_id", "status")
    ) == [
        (user.pk, "OPEN"),
        (first_actor.pk, "IN_REVIEW"),
        (closing_actor.pk, "CLOSED"),
    ]
    assert admin.post(ADMIN + identifier + "/delete/").status_code == 403
    set_grant(owner, first_actor.pk, "REVOKED", PASSWORD)
    assert reviewer.get(SUPPORT + "tickets/").status_code == 403
    with pytest.raises(ProtectedError):
        user.delete()
    User.objects.filter(pk=user.pk).update(is_active=False)
    assert client.get(API + identifier + "/").status_code == 403
    assert admin.get(detail).status_code == 200
    flush_constraints()


def test_revoked_staff_permission_is_rechecked(settings):
    from apps.accounts.support import set_grant

    owner = site_owner(settings)
    ticket_id = post_ticket(public_session(account())).json()["id"]
    reviewer, actor = support_browser(settings, owner)
    assert reviewer.get(SUPPORT + "tickets/").status_code == 200
    set_grant(owner, actor.pk, "DISABLED", PASSWORD)
    assert command(reviewer, ticket_id, "review", 1).status_code == 403
    set_grant(owner, actor.pk, "ACTIVE", PASSWORD)
    assert command(reviewer, ticket_id, "review", 1).status_code == 403


def test_integrity_rejects_direct_edits_and_missing_events(ticket_media):
    payload = post_ticket(public_session(account()), image=upload()).json()
    identifier = payload["id"]
    flush_constraints()
    for mutation in (
        lambda: Ticket.objects.filter(pk=identifier).update(description="Edited without authority"),
        lambda: Ticket.objects.filter(pk=identifier).update(category="OTHER"),
        lambda: Ticket.objects.filter(pk=identifier).update(status="IN_REVIEW", revision=2),
        lambda: TicketAttachment.objects.filter(ticket_id=identifier).update(byte_size=1),
        lambda: TicketAttachment.objects.filter(ticket_id=identifier).delete(),
        lambda: TicketEvent.objects.filter(ticket_id=identifier).update(status="CLOSED"),
        lambda: TicketEvent.objects.filter(ticket_id=identifier).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            mutation()
            flush_constraints()
    for table in ("tickets_ticketevent", "tickets_ticketattachment"):
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"TRUNCATE TABLE {table}")
    assert Ticket.objects.get(pk=identifier).status == "OPEN"


def test_storage_failure_leaves_reclaimable_draft_and_no_ticket(ticket_media, monkeypatch):
    def fail(*args):
        raise OSError("sensitive path")

    monkeypatch.setattr("apps.tickets.storage.TicketStorage.write", fail)
    response = post_ticket(public_session(account()), image=upload())
    assert response.status_code == 503 and b"sensitive path" not in response.content
    assert not Ticket.objects.exists()
    assert TicketAttachment.objects.filter(ticket__isnull=True).exists()
    assert media.maintain(10) == (1, 0, False)
    assert not TicketAttachment.objects.exists()


def test_rollback_cleanup_and_missing_attached_file(ticket_media, monkeypatch):
    client = public_session(account())
    surviving = post_ticket(client, image=upload()).json()
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise IntegrityError("injected audit failure")

        patch.setattr(services.TicketEvent.objects, "create", fail)
        assert post_ticket(client, image=upload()).status_code == 503
    assert Ticket.objects.count() == TicketEvent.objects.count() == 1
    assert len(list(ticket_media.iterdir())) == 2
    assert media.maintain(10) == (1, 0, False)
    files = list(ticket_media.iterdir())
    assert len(files) == 1
    row = TicketAttachment.objects.get(ticket_id=surviving["id"])
    assert files[0].name == row.storage_key and row.stored_at < now_db() + timedelta(seconds=1)
    files[0].unlink()
    assert client.get(surviving["attachment"]["url"]).status_code == 503
    assert TicketAttachment.objects.filter(pk=row.pk).exists()


def test_rate_and_validation_errors_are_localized_without_echoing_content(monkeypatch, caplog):
    from apps.accounts.security.repository import RateLimited

    client = public_session(account())
    content = "synthetic sensitive report"

    def limited(*_args):
        raise RateLimited(37)

    monkeypatch.setattr("apps.tickets.api.budget", limited)
    fa = client.post(
        API,
        {"category": "PAYMENT", "description": content},
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        HTTP_ACCEPT_LANGUAGE="fa",
    )
    en = client.post(
        API,
        {"category": "PAYMENT", "description": content},
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        HTTP_ACCEPT_LANGUAGE="en",
    )
    assert en.status_code == fa.status_code == 429
    assert en["Retry-After"] == fa["Retry-After"] == "37"
    assert en.json()["error"]["code"] == fa.json()["error"]["code"] == "rate_limited"
    assert en.json()["error"]["message"] != fa.json()["error"]["message"]
    assert content not in fa.content.decode() and content not in caplog.text
    assert not Ticket.objects.exists()


def test_expired_reservations_retry_without_touching_valid_attachment(ticket_media, monkeypatch):
    customer = account()
    identifier = post_ticket(public_session(customer), image=upload()).json()["id"]
    attached = TicketAttachment.objects.get(ticket_id=identifier)
    draft = media.stage(customer.pk, b"detached", (10, 10))
    assert media.maintain(10) == (0, 0, False)
    media.reclaim_soon(draft)
    storage = media.storages["ticket_media"]
    delete = storage.delete

    def unavailable(*_args):
        raise OSError("injected local storage error")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete", unavailable)
        assert media.maintain(10) == (0, 1, False)
    assert TicketAttachment.objects.get(pk=draft).cleanup_attempts == 1
    assert storage.delete == delete
    media.reclaim_soon(draft)
    assert media.maintain(10) == (1, 0, False)
    assert [path.name for path in ticket_media.iterdir()] == [attached.storage_key]
