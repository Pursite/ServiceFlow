from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from apps.accounts.services.authentication import public_user

from .models import Ticket


def own_tickets(actor):
    if not public_user(actor):
        raise PermissionDenied
    return Ticket.objects.filter(submitted_by=actor).select_related("attachment")


def require_support(actor, permission="view_ticket"):
    if not (
        actor.is_authenticated
        and actor.is_active
        and actor.is_staff
        and actor.retired_at is None
        and actor.has_perm("tickets.view_ticket")
        and actor.has_perm("tickets." + permission)
    ):
        raise PermissionDenied


def support_tickets(actor, permission="view_ticket"):
    require_support(actor, permission)
    return Ticket.objects.select_related("attachment")


def attachment_for(tickets, identifier):
    return get_object_or_404(
        tickets.filter(has_attachment=True, attachment__isnull=False), pk=identifier
    ).attachment
