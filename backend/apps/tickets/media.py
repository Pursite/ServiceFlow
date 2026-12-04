import logging
from datetime import timedelta
from time import monotonic

from django.core.files.storage import storages
from django.db import transaction
from django.http import FileResponse
from django.views.decorators.debug import sensitive_variables

from apps.accounts.services.errors import AccountError

from .models import TicketAttachment
from .policy import now_db

LOG = logging.getLogger("serviceflow.tickets")
RECLAIM_AFTER = timedelta(hours=1)


@sensitive_variables("data")
def stage(actor_id, data, dimensions):
    now = now_db()
    row = TicketAttachment.objects.create(
        uploader_id=actor_id,
        byte_size=len(data),
        width=dimensions[0],
        height=dimensions[1],
        created_at=now,
        reclaim_at=now + RECLAIM_AFTER,
    )
    try:
        with transaction.atomic():
            locked = TicketAttachment.objects.select_for_update().filter(pk=row.pk).first()
            if locked is None or locked.reclaim_at <= now_db():
                raise AccountError("ticket_media_unavailable", 503)
            storages["ticket_media"].write(locked.storage_key, data)
            locked.stored_at = now_db()
            locked.save(update_fields=["stored_at"])
    except OSError:
        reclaim_soon(row.pk)
        raise AccountError("ticket_media_unavailable", 503) from None
    return row.pk


def reclaim_soon(identifier):
    TicketAttachment.objects.filter(pk=identifier, ticket__isnull=True).update(reclaim_at=now_db())


def image_response(attachment):
    try:
        file = storages["ticket_media"].open(attachment.storage_key, "rb")
        if file.size != attachment.byte_size:
            file.close()
            raise OSError("Ticket file size differs from storage metadata.")
    except OSError:
        LOG.warning("Attached ticket image is unavailable.")
        raise AccountError("ticket_media_unavailable", 503) from None
    response = FileResponse(file, filename="ticket-image.webp", content_type="image/webp")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@transaction.atomic
def clean_one():
    row = (
        TicketAttachment.objects.select_for_update(skip_locked=True)
        .filter(ticket__isnull=True, reclaim_at__lte=now_db())
        .order_by("reclaim_at", "id")
        .first()
    )
    if row is None:
        return None
    try:
        storages["ticket_media"].delete(row.storage_key)
    except OSError:
        row.cleanup_attempts = min(row.cleanup_attempts + 1, 15)
        row.reclaim_at = now_db() + timedelta(minutes=min(60, 2**row.cleanup_attempts))
        row.save(update_fields=["cleanup_attempts", "reclaim_at"])
        LOG.warning("Detached ticket image cleanup will retry.")
        return False
    row.delete()
    return True


def maintain(limit):
    deadline = monotonic() + 10
    removed = deferred = 0
    for _ in range(limit):
        if monotonic() >= deadline:
            break
        result = clean_one()
        if result is None:
            break
        if result:
            removed += 1
        else:
            deferred += 1
    overdue = TicketAttachment.objects.filter(
        ticket__isnull=True, reclaim_at__lte=now_db()
    ).exists()
    return removed, deferred, overdue
