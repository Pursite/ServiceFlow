from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404

from apps.accounts.services.authentication import public_user

from .models import Status, Ticket


def own_tickets(actor):
    if not public_user(actor):
        raise PermissionDenied
    return Ticket.objects.filter(submitted_by=actor).select_related("attachment")


def attachment_for(tickets, identifier):
    return get_object_or_404(
        tickets.filter(has_attachment=True, attachment__isnull=False), pk=identifier
    ).attachment


def effective_status(ticket, now):
    if ticket.status == Status.IN_REVIEW and ticket.auto_close_at and ticket.auto_close_at <= now:
        return Status.CLOSED
    return ticket.status


def status_filter(rows, status, now):
    due = Q(status=Status.IN_REVIEW, auto_close_at__lte=now)
    if status == Status.CLOSED:
        return rows.filter(Q(status=Status.CLOSED) | due)
    if status == Status.IN_REVIEW:
        return rows.filter(status=status).exclude(due)
    return rows.filter(status=status)
