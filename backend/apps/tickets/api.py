from io import BytesIO
from types import SimpleNamespace
from uuid import UUID, uuid4

from django.db import DatabaseError
from django.http import JsonResponse, UnreadablePostError
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound, ParseError, UnsupportedMediaType, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.pagination import CursorPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.accounts.api.exceptions import handle_exception
from apps.accounts.api.permissions import FullSession, full_session
from apps.accounts.api.serializers import ErrorResponse
from apps.accounts.security.repository import RateLimited, SecurityUnavailable
from apps.accounts.security.request_budgets import consume
from apps.common.api_messages import error_body

from . import media, serializers, services
from .policy import BUDGETS, MAX_BODY_BYTES, PAGE_SIZE, now_db
from .selectors import attachment_for, closure_details, effective_status, own_tickets

API_ERRORS = dict.fromkeys((400, 403, 404, 409, 413, 415, 429, 503), ErrorResponse)
CSRF = OpenApiParameter("X-CSRFToken", str, OpenApiParameter.HEADER, required=True)
KEY = OpenApiParameter("Idempotency-Key", OpenApiTypes.UUID, OpenApiParameter.HEADER, required=True)


def budget(request, operation):
    limits, window = BUDGETS[operation]
    consume(request, namespace="tickets", operation=operation, limits=limits, window=window)


def private(response, request_id):
    response["Cache-Control"] = "private, no-store"
    response["X-Request-ID"] = str(request_id)
    return response


def exception_handler(error, context):
    if isinstance(error, ParseError):
        return Response(error_body("ticket_invalid_multipart"), status=400)
    if isinstance(error, UnsupportedMediaType):
        return Response(error_body("ticket_multipart_required"), status=415)
    if isinstance(error, (DatabaseError, SecurityUnavailable)):
        return Response(error_body("tickets_unavailable"), status=503)
    return handle_exception(error, context)


def output(ticket, now=None):
    now = now or now_db()
    attachment = getattr(ticket, "attachment", None) if ticket.has_attachment else None
    return {
        "id": ticket.pk,
        "category": ticket.category,
        "description": ticket.description,
        "status": effective_status(ticket.status, ticket.auto_close_at, now),
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
        "attachment": None
        if attachment is None
        else {
            "url": reverse("tickets:attachment", args=[ticket.pk]),
            "content_type": attachment.content_type,
            "byte_size": attachment.byte_size,
        },
    }


def ticket_state(ticket, now=None):
    now = now or now_db()
    status = effective_status(ticket.status, ticket.auto_close_at, now)
    event = None
    if ticket.status == "CLOSED":
        event = ticket.events.filter(revision=ticket.revision, status="CLOSED").first()
    closure = closure_details(
        status,
        ticket.auto_close_at,
        event.origin if event else None,
        event.occurred_at if event else None,
    )
    return {
        "status": status,
        "revision": ticket.revision,
        "last_message_at": ticket.last_message_at,
        "last_support_reply_at": ticket.last_support_reply_at,
        "auto_close_at": ticket.auto_close_at,
        "timeout_hours": ticket.timeout_hours,
        **closure,
        "evaluated_at": now,
        "can_reply": status != "CLOSED",
    }


def detail_output(ticket, *, support=False, now=None):
    now = now or now_db()
    result = output(ticket, now) | ticket_state(ticket, now)
    if support and result["status"] == "CLOSED":
        result["attachment"] = None
    if support and result["attachment"]:
        result["attachment"]["url"] = reverse("support-ticket-attachment", args=[ticket.pk])
    return serializers.TicketDetailOutput(result).data


class PrivateNegotiation(DefaultContentNegotiation):
    settings = SimpleNamespace(URL_FORMAT_OVERRIDE=None)


class TicketPagination(CursorPagination):
    page_size = PAGE_SIZE
    ordering = ("-created_at", "-id")

    def decode_cursor(self, request):
        value = request.query_params.get("cursor")
        if value is not None and (not value or len(value) > 256):
            raise ValidationError({"cursor": ["Invalid cursor."]}, code="invalid")
        try:
            cursor = super().decode_cursor(request)
            if cursor is not None and cursor.position is not None:
                stamp = parse_datetime(cursor.position)
                if stamp is None or stamp.utcoffset() is None:
                    raise ValueError
            return cursor
        except NotFound, ValueError, OverflowError:
            raise ValidationError({"cursor": ["Invalid cursor."]}, code="invalid") from None


class PrivateView(GenericAPIView):
    permission_classes = (FullSession,)
    parser_classes = ()
    serializer_class = serializers.TicketOutput
    content_negotiation_class = PrivateNegotiation
    query_fields = ()
    budget_operation = "read"

    def dispatch(self, request, *args, **kwargs):
        if not hasattr(request, "ticket_request_id"):
            request.ticket_request_id = uuid4()
        response = super().dispatch(request, *args, **kwargs)
        return private(response, request.ticket_request_id)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        for key, values in request.query_params.lists():
            if key not in self.query_fields or len(values) != 1:
                code = "unknown_field" if key not in self.query_fields else "duplicate_parameter"
                raise ValidationError({"non_field_errors": ["Invalid query."]}, code=code)
        if self.budget_operation:
            budget(request, self.budget_operation)

    def get_exception_handler(self):
        return exception_handler


@sensitive_variables("body")
def bound_multipart(request):
    declared = request.META.get("CONTENT_LENGTH", "")
    if declared and (not declared.isascii() or not declared.isdecimal()):
        return "ticket_invalid_multipart", 400
    if declared and (len(declared) > 9 or int(declared) > MAX_BODY_BYTES):
        return "request_too_large", 413

    # CSRF checks can access POST before DRF parses it. Replay only a bounded body.
    try:
        body = request.read(MAX_BODY_BYTES + 1)
    except UnreadablePostError:
        return "ticket_invalid_multipart", 400
    if len(body) > MAX_BODY_BYTES:
        return "request_too_large", 413
    if not body or (declared and int(declared) != len(body)):
        return "ticket_invalid_multipart", 400
    request._body = body
    request._stream = BytesIO(body)
    request.META["CONTENT_LENGTH"] = str(len(body))
    return None


class TicketCreate(PrivateView):
    parser_classes = (MultiPartParser,)
    budget_operation = None

    @method_decorator(sensitive_post_parameters())
    def dispatch(self, request, *args, **kwargs):
        request_id = request.ticket_request_id = uuid4()

        def reject(code, status):
            return private(JsonResponse(error_body(code), status=status), request_id)

        if request.method == "POST":
            if not full_session(request):
                code = "forbidden" if request.user.is_authenticated else "authentication_required"
                return reject(code, 403)
            try:
                budget(request, "submit")
            except SecurityUnavailable:
                return reject("tickets_unavailable", 503)
            except RateLimited as error:
                response = reject("rate_limited", 429)
                response["Retry-After"] = str(error.retry_after)
                return response
            if request.content_type != "multipart/form-data":
                return reject("ticket_multipart_required", 415)
            error = bound_multipart(request)
            if error is not None:
                return reject(*error)
        return private(self.checked_dispatch(request, *args, **kwargs), request_id)

    @method_decorator(csrf_protect)
    def checked_dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    @extend_schema(
        request={"multipart/form-data": serializers.Submission},
        parameters=[CSRF, KEY],
        responses={200: serializers.TicketOutput, 201: serializers.TicketOutput, **API_ERRORS},
    )
    @sensitive_variables("data", "serializer")
    def post(self, request):
        value = request.headers.get("Idempotency-Key", "")
        try:
            if len(value) != 36:
                raise ValueError
            key = UUID(value)
        except ValueError:
            raise ValidationError(
                {"idempotency_key": ["Invalid request key."]}, code="invalid"
            ) from None

        data = request.data
        if "image" in data:
            budget(request, "upload")
        for field, values in data.lists() if data else ():
            if field not in {"category", "description", "image"} or len(values) != 1:
                code = (
                    "unknown_field"
                    if field not in {"category", "description", "image"}
                    else "duplicate_parameter"
                )
                raise ValidationError(
                    {"non_field_errors": ["Invalid multipart fields."]}, code=code
                )
        serializer = serializers.Submission(data=data.dict() if data else {})
        serializer.is_valid(raise_exception=True)
        ticket, replayed = services.submit(
            request, key, correlation_id=request.ticket_request_id, **serializer.validated_data
        )
        return Response(
            serializers.TicketOutput(output(ticket)).data, status=200 if replayed else 201
        )


class TicketList(PrivateView):
    pagination_class = TicketPagination
    query_fields = ("cursor",)

    @extend_schema(responses={200: serializers.TicketOutput(many=True), **API_ERRORS})
    def get(self, request):
        from .notices import unread_rows

        now = now_db()
        rows = unread_rows(own_tickets(request.user), request.user, "CUSTOMER", now)
        page = self.paginate_queryset(rows)
        response = self.get_paginated_response(
            [
                dict(serializers.TicketOutput(output(ticket, now)).data, unread=ticket.unread)
                for ticket in page
            ]
        )
        response.data["unread_count"] = rows.filter(unread=True).count()
        return response


class TicketDetail(PrivateView):
    @extend_schema(responses={200: serializers.TicketDetailOutput, **API_ERRORS})
    def get(self, request, ticket_id):
        from .notices import acknowledgment

        ticket = get_object_or_404(own_tickets(request.user), pk=ticket_id)
        now = now_db()
        return Response(
            detail_output(ticket, now=now)
            | {
                "acknowledgment": acknowledgment(
                    ticket, now, "CUSTOMER", request.user, presented_state=True
                )
            }
        )


class TicketImage(PrivateView):
    budget_operation = "attachment"

    def perform_content_negotiation(self, request, force=False):
        # The success response is a FileResponse. JSON is used for errors.
        return self.get_renderers()[0], "application/json"

    @extend_schema(responses={(200, "image/webp"): OpenApiTypes.BINARY, **API_ERRORS})
    def get(self, request, ticket_id):
        return media.image_response(attachment_for(own_tickets(request.user), ticket_id))
