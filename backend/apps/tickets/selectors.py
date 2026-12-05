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


def effective_status(status, auto_close_at, now):
    if status == Status.IN_REVIEW and auto_close_at is not None and auto_close_at <= now:
        return Status.CLOSED
    return status


def closure_details(status, auto_close_at, origin, recorded_at):
    if status != Status.CLOSED:
        return {"closure_reason": None, "closed_at": None}
    if origin == "HUMAN":
        return {"closure_reason": "MANUAL", "closed_at": recorded_at}
    return {"closure_reason": "INACTIVITY", "closed_at": auto_close_at}


def due_closure(now):
    return Q(status=Status.IN_REVIEW, auto_close_at__lte=now)


def status_filter(rows, status, now):
    if status == Status.CLOSED:
        return rows.filter(Q(status=Status.CLOSED) | due_closure(now))
    if status == Status.IN_REVIEW:
        return rows.filter(status=status).exclude(due_closure(now))
    return rows.filter(status=status)


def active_tickets(rows, now):
    return rows.filter(status__in=(Status.OPEN, Status.IN_REVIEW)).exclude(due_closure(now))


def support_tickets(grant):
    return Ticket.objects.filter(
        assigned_grant=grant, assigned_grant_revision=grant.revision
    ).exclude(submitted_by_id=grant.user_id)


def support_ticket(grant, identifier, *, active=False, lock=False):
    rows = support_tickets(grant)
    if lock or active:
        rows = rows.select_for_update(of=("self",))
    ticket = get_object_or_404(rows, pk=identifier)
    if active:
        from .policy import now_db

        if effective_status(ticket.status, ticket.auto_close_at, now_db()) == Status.CLOSED:
            from django.http import Http404

            raise Http404
    return ticket
