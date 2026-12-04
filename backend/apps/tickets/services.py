import hashlib
import hmac
import json
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404
from django.views.decorators.debug import sensitive_variables

from apps.accounts.models import User
from apps.accounts.services.authentication import lock_public_session
from apps.accounts.services.errors import AccountError
from apps.common.images import ImageTooLarge, InvalidImage, read_image, sanitize_image

from . import media
from .models import Category, Status, Ticket, TicketAttachment, TicketEvent
from .policy import description as normalize_description
from .policy import now_db
from .selectors import own_tickets, require_support

LOCAL_KEY_ID = "local-v1"
FINGERPRINT_VERSION = 1

REVIEW_ACTIONS = {
    "review": (Status.OPEN, Status.IN_REVIEW, "review_ticket"),
    "close": (Status.IN_REVIEW, Status.CLOSED, "close_ticket"),
}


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
    return ticket, False


@transaction.atomic
def transition(actor, identifier, *, revision, action, correlation_id=None):
    if action not in REVIEW_ACTIONS:
        raise AccountError("invalid_transition", 409)
    before, after, permission = REVIEW_ACTIONS[action]
    require_support(actor, permission)
    current = User.objects.select_for_update().filter(pk=actor.pk).first()
    if current is None or current.get_session_auth_hash() != actor.get_session_auth_hash():
        raise PermissionDenied
    require_support(current, permission)
    ticket = get_object_or_404(Ticket.objects.select_for_update(), pk=identifier)
    if ticket.revision != revision:
        raise AccountError("ticket_stale_revision", 412)
    if ticket.status != before:
        raise AccountError("invalid_transition", 409)
    now = now_db()
    ticket.revision += 1
    ticket.status = after
    ticket.updated_at = now
    ticket.save(update_fields=["revision", "status", "updated_at"])
    TicketEvent.objects.create(
        ticket=ticket,
        actor=current,
        revision=ticket.revision,
        previous_status=before,
        status=after,
        occurred_at=now,
        correlation_id=correlation_id or uuid4(),
    )
    return ticket
