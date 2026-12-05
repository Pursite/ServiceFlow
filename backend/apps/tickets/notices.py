"""Current in-app acknowledgment positions derived from ticket records."""

from django.core import signing
from django.db import transaction
from django.db.models import BigIntegerField, Case, Count, F, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.api.support import strict_data
from apps.accounts.services.authentication import lock_public_session
from apps.accounts.support import require_session
from apps.common.private_api import PrivateAPI
from apps.tenants.api import query_params

from . import api
from .models import AuthorRole, TicketMessage, TicketReadState
from .policy import now_db
from .selectors import due_closure, own_tickets, support_ticket, support_tickets

SALT = "serviceflow.ticket.acknowledgment.v1"


def _opposite(audience):
    return AuthorRole.SUPPORT if audience == AuthorRole.CUSTOMER else AuthorRole.CUSTOMER


def _position(ticket, audience, messages):
    displayed = [message for message in messages if message.author_role == _opposite(audience)]
    if not displayed:
        return None
    oldest = min(displayed, key=lambda message: (message.created_at, message.pk))
    before = (
        ticket.messages.filter(author_role=oldest.author_role)
        .filter(
            Q(created_at__lt=oldest.created_at) | Q(created_at=oldest.created_at, pk__lt=oldest.pk)
        )
        .count()
    )
    return [before, before + len(displayed)]


def acknowledgment(ticket, now, audience, account, messages=(), *, presented_state=False):
    revision = ticket.revision + int(
        ticket.status == "IN_REVIEW"
        and ticket.auto_close_at is not None
        and ticket.auto_close_at <= now
    )
    return signing.dumps(
        {
            "ticket": str(ticket.pk),
            "account": account.pk,
            "audience": audience,
            "assignment": ticket.assignment_revision if audience == AuthorRole.SUPPORT else 0,
            "lifecycle": revision if presented_state else 0,
            "messages": _position(ticket, audience, messages),
        },
        salt=SALT,
    )


def unread_rows(rows, actor, audience, now):
    marker = TicketReadState.objects.filter(ticket=OuterRef("pk"), account=actor, audience=audience)
    messages = (
        TicketMessage.objects.filter(ticket=OuterRef("pk"), author_role=_opposite(audience))
        .order_by()
        .values("ticket")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return rows.annotate(
        notice_messages=Coalesce(Subquery(messages), Value(0)),
        notice_revision=Case(
            When(due_closure(now), then=F("revision") + 1),
            default=F("revision"),
            output_field=BigIntegerField(),
        ),
        seen_messages=Coalesce(
            Subquery(marker.values("message_count")), Value(0), output_field=BigIntegerField()
        ),
        seen_revision=Coalesce(
            Subquery(marker.values("lifecycle_revision")), Value(1), output_field=BigIntegerField()
        ),
        seen_assignment=Coalesce(
            Subquery(marker.values("assignment_revision")), Value(0), output_field=BigIntegerField()
        ),
    ).annotate(
        unread=Case(
            When(
                Q(notice_messages__gt=F("seen_messages"))
                | Q(notice_revision__gt=F("seen_revision"))
                | (
                    Q(assignment_revision__gt=F("seen_assignment"))
                    if audience == AuthorRole.SUPPORT
                    else Q(pk__isnull=True)
                ),
                then=Value(True),
            ),
            default=Value(False),
        )
    )


@transaction.atomic
def acknowledge(request, ticket_id, snapshot, *, support=False):
    if support:
        actor, grant, _ = require_session(request)
        ticket = support_ticket(grant, ticket_id, lock=True)
        audience, assignment = AuthorRole.SUPPORT, ticket.assignment_revision
    else:
        actor = lock_public_session(request)
        ticket = get_object_or_404(own_tickets(actor).select_for_update(of=("self",)), pk=ticket_id)
        audience, assignment = AuthorRole.CUSTOMER, 0
    try:
        data = signing.loads(snapshot, salt=SALT, max_age=300)
    except signing.BadSignature:
        raise Http404 from None
    if (data.get("ticket"), data.get("account"), data.get("audience"), data.get("assignment")) != (
        str(ticket.pk),
        actor.pk,
        audience,
        assignment,
    ):
        raise Http404
    row, _ = TicketReadState.objects.get_or_create(
        ticket=ticket,
        account=actor,
        audience=audience,
        defaults={"assignment_revision": assignment, "lifecycle_revision": 1},
    )
    position = data["messages"]
    if position and position[0] <= row.message_count:
        row.message_count = max(row.message_count, position[1])
    row.lifecycle_revision = max(row.lifecycle_revision, data["lifecycle"])
    row.save(update_fields=["message_count", "lifecycle_revision"])


class UnreadOutput(serializers.Serializer):
    evaluated_at = serializers.DateTimeField()
    unread_count = serializers.IntegerField()


class SnapshotInput(serializers.Serializer):
    snapshot = serializers.CharField(max_length=1024)


class Unread(PrivateAPI):
    support = False

    @extend_schema(responses=UnreadOutput)
    def get(self, request):
        query_params(request)
        api.budget(request, "read")
        with transaction.atomic():
            if self.support:
                actor, grant, _ = require_session(request)
                rows, audience = support_tickets(grant), AuthorRole.SUPPORT
            else:
                actor = request.user
                rows, audience = own_tickets(actor), AuthorRole.CUSTOMER
            now = now_db()
            return Response(
                {
                    "evaluated_at": now,
                    "unread_count": unread_rows(rows, actor, audience, now)
                    .filter(unread=True)
                    .count(),
                }
            )


class Acknowledge(PrivateAPI):
    support = False

    @extend_schema(request=SnapshotInput, responses={204: None})
    def post(self, request, ticket_id):
        query_params(request)
        api.budget(request, "read")
        data = strict_data(request, SnapshotInput)
        acknowledge(request, ticket_id, data["snapshot"], support=self.support)
        return Response(status=204)
