import hashlib
import hmac
import json
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.views.decorators.debug import sensitive_variables

from apps.accounts import owner_auth
from apps.accounts.models import User
from apps.accounts.services.authentication import lock_public_session
from apps.accounts.services.errors import AccountError
from apps.accounts.site_owner import is_site_owner
from apps.accounts.support import require_session
from apps.common.images import ImageTooLarge, InvalidImage, read_image, sanitize_image

from . import assignment, media
from .models import (
    AuthorRole,
    Category,
    Status,
    Ticket,
    TicketAttachment,
    TicketEvent,
    TicketMessage,
)
from .policy import DEFAULT_TIMEOUT_HOURS, MAX_TIMEOUT_HOURS, now_db, reply_text
from .policy import description as normalize_description
from .selectors import own_tickets, support_ticket

LOCAL_KEY_ID = "local-v1"
FINGERPRINT_VERSION = 1


@sensitive_variables("key", "terms")
def fingerprint(terms, key_id, version):
    key = settings.TICKETS_FINGERPRINT_KEYS.get(key_id)
    if key is None and not settings.PRODUCTION and key_id == LOCAL_KEY_ID:
        key = hmac.digest(
            settings.SECRET_KEY.encode(), b"serviceflow:tickets:local-fingerprint", "sha256"
        )
    if key is None or version != FINGERPRINT_VERSION:
        raise AccountError("tickets_unavailable", 503)
    return hmac.digest(key, terms, "sha256").hex()


@sensitive_variables("terms")
def replay(ticket, terms):
    if not hmac.compare_digest(
        ticket.fingerprint,
        fingerprint(terms, ticket.fingerprint_key_id, ticket.fingerprint_version),
    ):
        raise AccountError("idempotency_conflict", 409)
    return ticket, True


@sensitive_variables("description", "image", "original", "terms", "data")
def submit(request, key, *, category, description, image=None, correlation_id=None):
    if category not in Category.values:
        raise AccountError("validation_error", 400)
    try:
        description = normalize_description(description)
        original = None if image is None else read_image(image)
    except ValueError:
        raise AccountError("validation_error", 400) from None
    except ImageTooLarge:
        raise AccountError("request_too_large", 413) from None

    terms = json.dumps(
        [
            "ticket-submission",
            FINGERPRINT_VERSION,
            request.user.pk,
            str(key),
            category,
            description,
            None if original is None else hashlib.sha256(original).hexdigest(),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    existing = own_tickets(request.user).filter(submission_key=key).first()
    if existing is not None:
        with transaction.atomic():
            actor = lock_public_session(request)
            return replay(own_tickets(actor).get(pk=existing.pk), terms)
    key_id = settings.TICKETS_FINGERPRINT_ACTIVE_KEY_ID or LOCAL_KEY_ID
    digest = fingerprint(terms, key_id, FINGERPRINT_VERSION)
    staged = None
    if original is not None:
        try:
            data, dimensions = sanitize_image(original, image.name, image.content_type, verify=True)
        except InvalidImage:
            raise AccountError("invalid_image", 400) from None
        staged = media.stage(request.user.pk, data, dimensions)
    try:
        return finalize(
            request,
            key,
            category,
            description,
            key_id,
            digest,
            terms,
            staged,
            correlation_id or uuid4(),
        )
    except Exception:
        if staged is not None:
            try:
                media.reclaim_soon(staged)
            except DatabaseError:
                # The durable reservation remains eligible after its original deadline.
                pass
        raise


@transaction.atomic
@sensitive_variables("description", "digest", "terms")
def finalize(request, key, category, description, key_id, digest, terms, staged, correlation_id):
    actor = lock_public_session(request)
    existing = own_tickets(actor).filter(submission_key=key).first()
    if existing is not None:
        if staged is not None:
            media.reclaim_soon(staged)
        return replay(existing, terms)

    attachment = None
    if staged is not None:
        attachment = (
            TicketAttachment.objects.select_for_update()
            .filter(pk=staged, uploader=actor, ticket__isnull=True, stored_at__isnull=False)
            .first()
        )
    now = now_db()
    if staged is not None and (attachment is None or attachment.reclaim_at <= now):
        raise AccountError("ticket_media_unavailable", 503)

    ticket = Ticket.objects.create(
        submitted_by=actor,
        submission_key=key,
        fingerprint=digest,
        fingerprint_key_id=key_id,
        category=category,
        description=description,
        created_at=now,
        updated_at=now,
        has_attachment=attachment is not None,
    )
    if attachment is not None:
        attachment.ticket = ticket
        attachment.reclaim_at = None
        attachment.save(update_fields=["ticket", "reclaim_at"])
    TicketEvent.objects.create(
        ticket=ticket,
        actor=actor,
        revision=1,
        status=Status.OPEN,
        occurred_at=now,
        correlation_id=correlation_id,
    )
    if settings.PLATFORM_SUPPORT_ENABLED:
        transaction.on_commit(lambda: assignment.try_assignment(ticket.pk), robust=True)
    return ticket, False


def change_status(ticket, status, now, *, actor=None, correlation_id=None):
    previous = ticket.status
    ticket.revision += 1
    ticket.status = status
    ticket.updated_at = now
    ticket.save(update_fields=["revision", "status", "updated_at"])
    TicketEvent.objects.create(
        ticket=ticket,
        actor=actor,
        origin="HUMAN" if actor is not None else "SYSTEM",
        revision=ticket.revision,
        previous_status=previous,
        status=status,
        occurred_at=now,
        correlation_id=correlation_id or uuid4(),
    )


def close_if_due(ticket, now, correlation_id=None):
    if (
        ticket.status == Status.IN_REVIEW
        and ticket.auto_close_at is not None
        and ticket.auto_close_at <= now
    ):
        change_status(ticket, Status.CLOSED, now, correlation_id=correlation_id)
        return True
    return False


@transaction.atomic
def close_next():
    ticket = (
        Ticket.objects.select_for_update(skip_locked=True)
        .filter(status=Status.IN_REVIEW, auto_close_at__lte=now_db())
        .order_by("auto_close_at", "id")
        .first()
    )
    return ticket is not None and close_if_due(ticket, now_db())


def locked_ticket(identifier, *, customer=None):
    rows = Ticket.objects.select_for_update()
    if customer is not None:
        rows = rows.filter(submitted_by=customer)
    return get_object_or_404(rows, pk=identifier)


def _staff_ticket(request, identifier, expected_assignment, *, owner=False):
    if owner:
        actor, _, _ = owner_auth.require_session(request, lock=True)
        return actor, locked_ticket(identifier)
    actor, grant, _ = require_session(request)
    ticket = support_ticket(grant, identifier, lock=True)
    if expected_assignment is None:
        raise AccountError("revision_required", 428)
    if expected_assignment != ticket.assignment_revision:
        raise AccountError("ticket_stale_assignment", 412)
    return actor, ticket


def transition(
    request,
    identifier,
    *,
    revision,
    action,
    expected_assignment=None,
    owner=False,
    correlation_id=None,
):
    if action not in ("review", "close"):
        raise AccountError("invalid_transition", 409)
    with transaction.atomic():
        actor, ticket = _staff_ticket(request, identifier, expected_assignment, owner=owner)
        now = now_db()
        expired = close_if_due(ticket, now, correlation_id)
        if not expired:
            if ticket.revision != revision:
                raise AccountError("ticket_stale_revision", 412)
            if ticket.status == Status.CLOSED or (
                action == "review" and ticket.status != Status.OPEN
            ):
                raise AccountError("invalid_transition", 409)
            status = Status.IN_REVIEW if action == "review" else Status.CLOSED
            change_status(ticket, status, now, actor=actor, correlation_id=correlation_id)
    if expired:
        raise AccountError("ticket_closed", 409)
    return ticket


def extend_deadline(
    request,
    identifier,
    *,
    hours,
    support_reply_at,
    owner=False,
    backoffice_owner=False,
    expected_assignment=None,
    correlation_id=None,
):
    if type(hours) is not int or not DEFAULT_TIMEOUT_HOURS <= hours <= MAX_TIMEOUT_HOURS:
        raise AccountError("validation_error", 400)
    with transaction.atomic():
        if owner:
            actor = User.objects.select_for_update().filter(pk=request.user.pk).first()
            if (
                not is_site_owner(actor)
                or actor.get_session_auth_hash() != request.user.get_session_auth_hash()
            ):
                raise PermissionDenied
            ticket = locked_ticket(identifier)
        else:
            _, ticket = _staff_ticket(
                request, identifier, expected_assignment, owner=backoffice_owner
            )
        expired = close_if_due(ticket, now_db(), correlation_id)
        if not expired:
            if ticket.status == Status.CLOSED:
                raise AccountError("ticket_closed", 409)
            if ticket.last_support_reply_at is None:
                raise AccountError("invalid_transition", 409)
            if ticket.last_support_reply_at != support_reply_at:
                raise AccountError("ticket_stale_revision", 412)
            if hours < ticket.timeout_hours:
                raise AccountError("invalid_transition", 409)
            if hours > ticket.timeout_hours:
                ticket.timeout_hours = hours
                ticket.auto_close_at = ticket.last_support_reply_at + timedelta(hours=hours)
                try:
                    with transaction.atomic():
                        ticket.save(update_fields=["timeout_hours", "auto_close_at"])
                except IntegrityError as failure:
                    cause = getattr(failure.__cause__, "diag", None)
                    if getattr(cause, "constraint_name", None) != "tickets_reply_expired":
                        raise
                    ticket.refresh_from_db()
                    expired = close_if_due(ticket, now_db(), correlation_id)
                    if not expired:
                        raise
    if expired:
        raise AccountError("ticket_closed", 409)
    return ticket


@sensitive_variables("body", "terms")
def reply(
    request,
    identifier,
    key,
    body,
    *,
    support=False,
    owner=False,
    expected_assignment=None,
    correlation_id=None,
):
    try:
        body = reply_text(body)
    except ValueError:
        raise AccountError("validation_error", 400) from None
    with transaction.atomic():
        if support or owner:
            actor, ticket = _staff_ticket(request, identifier, expected_assignment, owner=owner)
            role = AuthorRole.SUPPORT
        else:
            actor = lock_public_session(request)
            ticket = locked_ticket(identifier, customer=actor)
            role = AuthorRole.CUSTOMER
        terms = json.dumps(
            ["ticket-reply", FINGERPRINT_VERSION, str(identifier), actor.pk, role, str(key), body],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        prior = ticket.messages.filter(author=actor, request_key=key).first()
        if prior is not None:
            replay(prior, terms)
            return ticket, prior, True
        now = now_db()
        if ticket.status == Status.CLOSED:
            raise AccountError("ticket_closed", 409)
        expired = close_if_due(ticket, now, correlation_id)
        if not expired:
            key_id = settings.TICKETS_FINGERPRINT_ACTIVE_KEY_ID or LOCAL_KEY_ID
            digest = fingerprint(terms, key_id, FINGERPRINT_VERSION)
            try:
                with transaction.atomic():
                    message = TicketMessage.objects.create(
                        ticket=ticket,
                        author=actor,
                        author_role=role,
                        body=body,
                        created_at=now,
                        request_key=key,
                        fingerprint=digest,
                        fingerprint_key_id=key_id,
                        correlation_id=correlation_id or uuid4(),
                    )
            except IntegrityError as failure:
                cause = getattr(failure.__cause__, "diag", None)
                if getattr(cause, "constraint_name", None) != "tickets_reply_expired":
                    raise
                expired = close_if_due(ticket, now_db(), correlation_id)
                if not expired:
                    raise
            if not expired:
                if role == AuthorRole.SUPPORT and ticket.status == Status.OPEN:
                    change_status(
                        ticket, Status.IN_REVIEW, now, actor=actor, correlation_id=correlation_id
                    )
                ticket.last_message_at = now
                if role == AuthorRole.SUPPORT:
                    ticket.last_support_reply_at = now
                    ticket.timeout_hours = DEFAULT_TIMEOUT_HOURS
                    ticket.auto_close_at = now + timedelta(hours=DEFAULT_TIMEOUT_HOURS)
                ticket.save(
                    update_fields=[
                        "last_message_at",
                        "last_support_reply_at",
                        "timeout_hours",
                        "auto_close_at",
                    ]
                )
                return ticket, message, False
    raise AccountError("ticket_closed", 409)
