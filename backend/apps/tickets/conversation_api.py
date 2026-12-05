from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils.dateparse import parse_date
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers as drf
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from apps.accounts import owner_auth
from apps.accounts.api.support import strict_data
from apps.accounts.services.errors import AccountError
from apps.accounts.site_owner import is_site_owner
from apps.accounts.support import require_session
from apps.common.private_api import PrivateAPI
from apps.tenants.api import idempotency_key, query_params, revision

from . import media, notices, serializers, services
from .api import API_ERRORS, CSRF, KEY, TicketPagination, detail_output, ticket_state
from .models import AuthorRole, Category, Status, Ticket
from .policy import now_db
from .selectors import (
    active_tickets,
    attachment_for,
    effective_status,
    own_tickets,
    status_filter,
    support_ticket,
    support_tickets,
)


class MessagePage(TicketPagination):
    pass


def assignment_revision(request):
    value = request.headers.get("If-Assignment-Match", "")
    if not value:
        return None
    if (
        len(value) not in range(3, 22)
        or value[0] != '"'
        or value[-1] != '"'
        or not value[1:-1].isascii()
        or not value[1:-1].isdecimal()
    ):
        raise ValidationError({"assignment_revision": ["Supply a quoted revision number."]})
    return int(value[1:-1])


def get_thread(request, identifier, *, support=False, owner=False, lock=False):
    if support:
        _, grant, _ = require_session(request)
        return support_ticket(grant, identifier, lock=lock)
    if owner:
        owner_auth.require_session(request, lock=lock)
        rows = Ticket.objects.all()
    else:
        rows = own_tickets(request.user)
    if lock:
        rows = rows.select_for_update(of=("self",))
    return get_object_or_404(rows, pk=identifier)


def _assignment(ticket):
    return {
        "assignment": {"account_id": ticket.assigned_grant_id}
        if ticket.assigned_grant_id is not None
        else None,
        "assignment_revision": ticket.assignment_revision,
    }


@method_decorator(sensitive_post_parameters(), name="dispatch")
class Messages(PrivateAPI):
    pagination_class = MessagePage
    serializer_class = serializers.MessageOutput
    support = False
    owner = False

    @extend_schema(responses={200: serializers.MessageOutput(many=True), **API_ERRORS})
    def get(self, request, ticket_id):
        query_params(request, "cursor")
        services_budget(request, "read")
        with transaction.atomic():
            ticket = get_thread(
                request, ticket_id, support=self.support, owner=self.owner, lock=True
            )
            page = self.paginate_queryset(ticket.messages.all())
            response = self.get_paginated_response(self.serializer_class(page, many=True).data)
            if not self.owner:
                response.data["acknowledgment"] = notices.acknowledgment(
                    ticket,
                    now_db(),
                    AuthorRole.SUPPORT if self.support else AuthorRole.CUSTOMER,
                    request.user,
                    page,
                )
            return response

    @extend_schema(
        request=serializers.ReplyInput,
        parameters=[CSRF, KEY],
        responses={201: serializers.ReplyOutput, 200: serializers.ReplyOutput, **API_ERRORS},
    )
    @sensitive_variables()
    def post(self, request, ticket_id):
        query_params(request)
        services_budget(request, "reply")
        data = strict_data(request, serializers.ReplyInput)
        ticket, message, replayed = services.reply(
            request,
            ticket_id,
            idempotency_key(request),
            data["body"],
            support=self.support,
            owner=self.owner,
            expected_assignment=assignment_revision(request) if self.support else None,
            correlation_id=request.private_request_id,
        )
        return Response(
            {
                "message": self.serializer_class(message).data,
                "ticket_state": serializers.TicketStateOutput(ticket_state(ticket)).data,
            },
            status=200 if replayed else 201,
        )


def services_budget(request, operation):
    from apps.accounts.security.request_budgets import consume

    consume(
        request,
        namespace="ticket-conversation",
        operation=operation,
        limits=(10, 40, 240) if operation == "reply" else (60, 240, 1_200),
        window=60,
    )


class SupportMessages(Messages):
    support = True
    serializer_class = serializers.SupportMessageOutput

    @extend_schema(responses={200: serializers.SupportMessageOutput(many=True), **API_ERRORS})
    def get(self, request, ticket_id):
        return super().get(request, ticket_id)

    @extend_schema(
        request=serializers.ReplyInput,
        parameters=[CSRF, KEY],
        responses={
            201: serializers.SupportReplyOutput,
            200: serializers.SupportReplyOutput,
            **API_ERRORS,
        },
    )
    def post(self, request, ticket_id):
        return super().post(request, ticket_id)


def _date(value):
    try:
        dated = parse_date(value)
        if dated is None or value != dated.isoformat():
            raise ValueError
        return datetime.combine(dated, time.min, tzinfo=ZoneInfo("Asia/Tehran"))
    except ValueError:
        raise ValidationError({"from": ["Supply an ISO local date."]}) from None


def _date_filters(rows, params):
    for start, end, field in (
        ("from", "to", "created_at"),
        ("activity_from", "activity_to", "activity_at"),
    ):
        if start in params or end in params:
            if start not in params or end not in params:
                raise ValidationError({start: ["Supply both date bounds."]})
            lower, upper = _date(params[start]), _date(params[end])
            if not timedelta(0) < upper - lower <= timedelta(days=366):
                raise ValidationError({start: ["Choose a range of up to 366 local dates."]})
            rows = rows.filter(**{f"{field}__gte": lower, f"{field}__lt": upper})
    return rows


class SupportQueue(PrivateAPI):
    owner = False
    serializer_class = serializers.QueueTicketOutput

    @extend_schema(responses={200: serializers.QueueTicketOutput(many=True), **API_ERRORS})
    def get(self, request):
        from apps.reports.api import page_data, uuid_filter

        filters = (
            "cursor",
            "status",
            "category",
            "ticket_id",
            "from",
            "to",
            "activity_from",
            "activity_to",
            "awaiting_reply",
            "due_soon",
        )
        params = query_params(
            request, *filters, *(("assignee_id", "assignment_state") if self.owner else ())
        )
        services_budget(request, "read")
        with transaction.atomic():
            if self.owner:
                owner_auth.require_session(request, lock=True)
                rows = Ticket.objects.all()
            else:
                actor, grant, _ = require_session(request)
                rows = support_tickets(grant)
            now = now_db()
            unread_count = None
            if not self.owner:
                rows = notices.unread_rows(rows, actor, AuthorRole.SUPPORT, now)
                unread_count = rows.filter(unread=True).count()
            if "status" in params:
                if params["status"] not in Status.values:
                    raise ValidationError({"status": ["Invalid status."]})
                rows = status_filter(rows, params["status"], now)
            if "category" in params:
                if params["category"] not in Category.values:
                    raise ValidationError({"category": ["Invalid category."]})
                rows = rows.filter(category=params["category"])
            ticket_id = uuid_filter(params, "ticket_id")
            if ticket_id:
                rows = rows.filter(pk=ticket_id)
            for key, predicate in (
                ("awaiting_reply", Q(last_support_reply_at__isnull=True)),
                (
                    "due_soon",
                    Q(auto_close_at__gt=now, auto_close_at__lte=now + timedelta(minutes=30)),
                ),
            ):
                if key in params:
                    if params[key] not in ("true", "false"):
                        raise ValidationError({key: ["Supply true or false."]})
                    rows = active_tickets(rows, now).filter(
                        predicate if params[key] == "true" else ~predicate
                    )
            if self.owner:
                from apps.tickets.assignment import valid_assignments

                rows = valid_assignments(rows)
                if params.get("assignment_state") == "UNASSIGNED":
                    rows = active_tickets(rows, now).filter(valid_assignment=False)
                elif params.get("assignment_state") == "ASSIGNED":
                    rows = rows.filter(valid_assignment=True)
                elif "assignment_state" in params:
                    raise ValidationError({"assignment_state": ["Invalid assignment state."]})
                if "assignee_id" in params:
                    value = params["assignee_id"]
                    if not value.isascii() or not value.isdecimal() or len(value) > 18:
                        raise ValidationError({"assignee_id": ["Invalid account identifier."]})
                    rows = rows.filter(assigned_grant_id=int(value), valid_assignment=True)
            from django.db.models.functions import Coalesce

            rows = _date_filters(
                rows.annotate(activity_at=Coalesce("last_message_at", "updated_at")), params
            )
            fields = [
                "id",
                "category",
                "status",
                "created_at",
                "updated_at",
                "assignment_revision",
                "last_message_at",
                "auto_close_at",
                "assigned_grant_id",
                "valid_assignment" if self.owner else "unread",
            ]

            def project(row):
                grant_id = row.pop("assigned_grant_id")
                row["assignment"] = {"account_id": grant_id} if grant_id is not None else None
                row["status"] = effective_status(row["status"], row["auto_close_at"], now)
                row["display_title"] = str(Category(row["category"]).label)
                return row

            payload = page_data(
                request,
                rows.values(*fields),
                "created_at",
                bound_scope="owner-tickets" if self.owner else f"assigned-tickets:{grant.revision}",
                project=project,
            )
            if unread_count is not None:
                payload["unread_count"] = unread_count
            return Response({"evaluated_at": now, **payload})


class SupportDetail(PrivateAPI):
    owner = False

    @extend_schema(responses={200: serializers.TicketDetailOutput, **API_ERRORS})
    def get(self, request, ticket_id):
        query_params(request)
        services_budget(request, "read")
        with transaction.atomic():
            ticket = get_thread(
                request, ticket_id, support=not self.owner, owner=self.owner, lock=True
            )
            now = now_db()
            result = detail_output(ticket, support=not self.owner, now=now) | _assignment(ticket)
            if self.owner and result["attachment"]:
                from django.urls import reverse

                result["attachment"]["url"] = reverse(
                    "backoffice-owner-ticket-attachment", args=[ticket.pk]
                )
            if not self.owner:
                result["acknowledgment"] = notices.acknowledgment(
                    ticket, now, AuthorRole.SUPPORT, request.user, presented_state=True
                )
            return Response(result)


class SupportAttachment(PrivateAPI):
    owner = False

    def perform_content_negotiation(self, request, force=False):
        return self.get_renderers()[0], "application/json"

    @extend_schema(responses={(200, "image/webp"): OpenApiTypes.BINARY, **API_ERRORS})
    def get(self, request, ticket_id):
        query_params(request)
        services_budget(request, "read")
        with transaction.atomic():
            if self.owner:
                owner_auth.require_session(request, lock=True)
            else:
                _, grant, _ = require_session(request)
                support_ticket(grant, ticket_id, active=True)
            return media.image_response(
                attachment_for(Ticket.objects.select_related("attachment"), ticket_id)
            )


class SupportTransition(PrivateAPI):
    action = None
    owner = False

    @extend_schema(
        request=None,
        parameters=[CSRF],
        responses={200: serializers.TicketStateOutput, **API_ERRORS},
    )
    def post(self, request, ticket_id):
        query_params(request)
        strict_data(request, drf.Serializer)
        services_budget(request, "write")
        expected = revision(request)
        if expected is None:
            raise AccountError("ticket_stale_revision", 412)
        ticket = services.transition(
            request,
            ticket_id,
            revision=expected,
            action=self.action,
            owner=self.owner,
            expected_assignment=None if self.owner else assignment_revision(request),
            correlation_id=request.private_request_id,
        )
        return Response(serializers.TicketStateOutput(ticket_state(ticket)).data)


class OwnerPermission(BasePermission):
    def has_permission(self, request, view):
        return is_site_owner(request.user)


class ExtendDeadline(PrivateAPI):
    owner = False
    backoffice_owner = False

    @extend_schema(
        request=serializers.DeadlineInput,
        parameters=[CSRF],
        responses={200: serializers.TicketStateOutput, **API_ERRORS},
    )
    def post(self, request, ticket_id):
        query_params(request)
        services_budget(request, "write")
        ticket = services.extend_deadline(
            request,
            ticket_id,
            owner=self.owner,
            backoffice_owner=self.backoffice_owner,
            expected_assignment=None
            if self.owner or self.backoffice_owner
            else assignment_revision(request),
            correlation_id=request.private_request_id,
            **strict_data(request, serializers.DeadlineInput),
        )
        return Response(serializers.TicketStateOutput(ticket_state(ticket)).data)


class OwnerExtendDeadline(ExtendDeadline):
    permission_classes = (OwnerPermission,)
    owner = True


urlpatterns = [
    path("tickets/unread/", notices.Unread.as_view(support=True), name="support-ticket-unread"),
    path(
        "tickets/<uuid:ticket_id>/acknowledge/",
        notices.Acknowledge.as_view(support=True),
        name="support-ticket-acknowledge",
    ),
    path("tickets/", SupportQueue.as_view(), name="support-ticket-queue"),
    path("tickets/<uuid:ticket_id>/", SupportDetail.as_view(), name="support-ticket-detail"),
    path(
        "tickets/<uuid:ticket_id>/attachment/",
        SupportAttachment.as_view(),
        name="support-ticket-attachment",
    ),
    path(
        "tickets/<uuid:ticket_id>/messages/",
        SupportMessages.as_view(),
        name="support-ticket-messages",
    ),
    path(
        "tickets/<uuid:ticket_id>/review/",
        SupportTransition.as_view(action="review"),
        name="support-ticket-review",
    ),
    path(
        "tickets/<uuid:ticket_id>/close/",
        SupportTransition.as_view(action="close"),
        name="support-ticket-close",
    ),
    path(
        "tickets/<uuid:ticket_id>/deadline/",
        ExtendDeadline.as_view(),
        name="support-ticket-deadline",
    ),
]
