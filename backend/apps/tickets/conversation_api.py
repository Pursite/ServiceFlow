from uuid import UUID

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers as drf
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from apps.accounts.api.support import strict_data
from apps.accounts.services.errors import AccountError
from apps.accounts.site_owner import is_site_owner
from apps.accounts.support import require_session
from apps.common.private_api import PrivateAPI
from apps.tenants.api import idempotency_key, query_params, revision

from . import media, serializers, services
from .api import API_ERRORS, CSRF, KEY, TicketPagination, detail_output, ticket_state
from .models import Category, Status, Ticket
from .policy import now_db
from .selectors import attachment_for, effective_status, own_tickets, status_filter


class MessagePage(TicketPagination):
    pass


def get_thread(request, identifier, *, support=False):
    rows = Ticket.objects.select_related("attachment") if support else own_tickets(request.user)
    return get_object_or_404(rows, pk=identifier)


@method_decorator(sensitive_post_parameters(), name="dispatch")
class Messages(PrivateAPI):
    pagination_class = MessagePage
    serializer_class = serializers.MessageOutput
    support = False

    @extend_schema(responses={200: serializers.MessageOutput(many=True), **API_ERRORS})
    def get(self, request, ticket_id):
        query_params(request, "cursor")
        services_budget(request, "read")
        with transaction.atomic():
            if self.support:
                require_session(request)
            ticket = get_thread(request, ticket_id, support=self.support)
            page = self.paginate_queryset(ticket.messages.all())
            return self.get_paginated_response(self.serializer_class(page, many=True).data)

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


class SupportQueue(PrivateAPI):
    pagination_class = TicketPagination
    serializer_class = serializers.QueueTicketOutput

    @extend_schema(responses={200: serializers.QueueTicketOutput(many=True), **API_ERRORS})
    def get(self, request):
        params = query_params(request, "cursor", "status", "category", "ticket_id")
        services_budget(request, "read")
        with transaction.atomic():
            require_session(request)
            now = now_db()
            rows = Ticket.objects.all()
            if "status" in params:
                if params["status"] not in Status.values:
                    raise ValidationError({"status": ["Invalid status."]})
                rows = status_filter(rows, params["status"], now)
            if "category" in params:
                if params["category"] not in Category.values:
                    raise ValidationError({"category": ["Invalid category."]})
                rows = rows.filter(category=params["category"])
            if "ticket_id" in params:
                try:
                    rows = rows.filter(pk=UUID(params["ticket_id"]))
                except ValueError:
                    raise ValidationError({"ticket_id": ["Invalid ticket ID."]}) from None
            page = self.paginate_queryset(rows)
            projections = [
                {
                    "id": ticket.pk,
                    "category": ticket.category,
                    "status": effective_status(ticket.status, ticket.auto_close_at, now),
                    "created_at": ticket.created_at,
                    "updated_at": ticket.updated_at,
                }
                for ticket in page
            ]
            return self.get_paginated_response(self.serializer_class(projections, many=True).data)


class SupportDetail(PrivateAPI):
    @extend_schema(responses={200: serializers.TicketDetailOutput, **API_ERRORS})
    def get(self, request, ticket_id):
        query_params(request)
        services_budget(request, "read")
        with transaction.atomic():
            require_session(request)
            return Response(
                detail_output(get_thread(request, ticket_id, support=True), support=True)
            )


class SupportAttachment(PrivateAPI):
    def perform_content_negotiation(self, request, force=False):
        return self.get_renderers()[0], "application/json"

    @extend_schema(responses={(200, "image/webp"): OpenApiTypes.BINARY, **API_ERRORS})
    def get(self, request, ticket_id):
        query_params(request)
        services_budget(request, "read")
        with transaction.atomic():
            require_session(request)
            return media.image_response(
                attachment_for(Ticket.objects.select_related("attachment"), ticket_id)
            )


class SupportTransition(PrivateAPI):
    action = None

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
            correlation_id=request.private_request_id,
        )
        return Response(serializers.TicketStateOutput(ticket_state(ticket)).data)


class OwnerPermission(BasePermission):
    def has_permission(self, request, view):
        return is_site_owner(request.user)


class ExtendDeadline(PrivateAPI):
    owner = False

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
            correlation_id=request.private_request_id,
            **strict_data(request, serializers.DeadlineInput),
        )
        return Response(serializers.TicketStateOutput(ticket_state(ticket)).data)


class OwnerExtendDeadline(ExtendDeadline):
    permission_classes = (OwnerPermission,)
    owner = True


urlpatterns = [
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
