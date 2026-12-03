from datetime import timedelta

from django.db import DatabaseError
from django.db.models import Exists, F, OuterRef, Q
from django.utils.translation import get_language
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers as s
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import CursorPagination
from rest_framework.response import Response

from apps.accounts.models import User
from apps.accounts.services.authentication import public_user
from apps.common.api_messages import error_body
from apps.scheduling import engine
from apps.scheduling.api import data_for, validation_fields
from apps.scheduling.rate_limits import require_budget_for
from apps.scheduling.serializers import (
    AbsoluteMinute,
    DateRange,
    OfferingInput,
    StrictSerializer,
    issue,
)
from apps.tenants import api as tenant_api
from apps.tenants import services as tenants
from apps.tenants.models import MemberStatus, Role

from . import services
from .models import AdmissionMode, Booking, BookingChangeRequest, ChangeState, ChangeType, State


class HoldInput(StrictSerializer):
    starts_at = AbsoluteMinute()
    offerings = OfferingInput(many=True, min_length=1, max_length=5)

    def validate(self, data):
        if len({item["id"] for item in data["offerings"]}) != len(data["offerings"]):
            issue("offerings", "duplicate_parameter")
        return data


class ChangeInput(StrictSerializer):
    type = s.ChoiceField(choices=ChangeType.values)
    reason = s.CharField(max_length=240, required=False, allow_blank=True, default="")
    proposed_starts_at = AbsoluteMinute(required=False)

    def validate(self, data):
        if (data["type"] == ChangeType.RESCHEDULE) != ("proposed_starts_at" in data):
            issue("proposed_starts_at", "invalid")
        return data


class DecisionInput(StrictSerializer):
    decision = s.ChoiceField(choices=("ACCEPT", "REJECT"))


class EmptyInput(StrictSerializer):
    pass


class BookingFilters(DateRange):
    max_days = 90
    horizon = 90
    view = s.ChoiceField(
        choices=("upcoming", "past", "cancelled", "held", "expired"), required=False
    )
    state = s.ChoiceField(choices=State.values, required=False)
    provider = s.UUIDField(required=False)

    def get_fields(self):
        fields = super().get_fields()
        fields["from"].required = fields["to"].required = False
        return fields

    def validate(self, data):
        from_date, to_date = data.get("from"), data.get("to")
        if (from_date is None) != (to_date is None):
            issue("from", "booking_query_range")
        if from_date is not None and not 1 <= (to_date - from_date).days <= self.max_days:
            issue("to", "booking_query_range")
        return data


class SummaryOutput(s.Serializer):
    id = s.UUIDField()
    staff_profile_id = s.UUIDField()
    provider_label = s.CharField()
    starts_at = s.DateTimeField()
    ends_at = s.DateTimeField()
    state = s.ChoiceField(choices=State.values)
    phase = s.ChoiceField(choices=("UPCOMING", "ONGOING", "PAST", "HELD", "CANCELLED", "EXPIRED"))
    revision = s.CharField()
    can_recover = s.BooleanField()


class ItemOutput(s.Serializer):
    name = s.CharField()
    description = s.CharField()
    price_tomans = s.CharField()
    duration_minutes = s.IntegerField()


class BookingOutput(SummaryOutput):
    tenant_id = s.UUIDField()
    tenant_label = s.CharField()
    participant_role = s.ChoiceField(choices=("CUSTOMER", "PROVIDER"))
    customer_name = s.CharField(required=False)
    original_starts_at = s.DateTimeField()
    hold_expires_at = s.DateTimeField(allow_null=True)
    checkout_supported = s.BooleanField()
    has_request_history = s.BooleanField()
    total_tomans = s.CharField()
    price_unit = s.CharField()
    deposit_policy = s.CharField()
    items = ItemOutput(many=True)
    allowed_actions = s.ListField(child=s.CharField())


class ChangeOutput(s.Serializer):
    id = s.UUIDField()
    type = s.ChoiceField(choices=ChangeType.values, source="kind")
    state = s.ChoiceField(choices=ChangeState.values)
    original_starts_at = s.DateTimeField()
    proposed_starts_at = s.DateTimeField(allow_null=True)
    reason = s.CharField()
    deadline = s.DateTimeField()
    created_at = s.DateTimeField()
    decided_at = s.DateTimeField(allow_null=True)
    is_proposer = s.BooleanField()
    revision = s.CharField()


def _effective(row, now):
    if row.state == State.HELD and row.hold_expires_at <= now:
        return State.EXPIRED
    return row.state


def summary(row, now, *, actor=None, recovery=False):
    state = _effective(row, now)
    phase = state
    if state == State.CONFIRMED:
        phase = "PAST" if row.ends_at <= now else "ONGOING" if row.starts_at <= now else "UPCOMING"
    return {
        "id": row.pk,
        "staff_profile_id": row.staff_profile_id,
        "provider_label": row.provider_label,
        "starts_at": row.starts_at,
        "ends_at": row.ends_at,
        "state": state,
        "phase": phase,
        "revision": row.revision,
        "can_recover": bool(
            recovery
            and actor.pk != row.customer_id
            and state == State.CONFIRMED
            and services.prep_start(row) > now
            and not public_user(row.provider)
        ),
    }


def detail(row, actor, now):
    result = summary(row, now)
    customer = actor.pk == row.customer_id
    if actor.pk == row.provider_id and row.confirmed_at is not None:
        if hasattr(row, "customer_first_name"):
            names = (row.customer_first_name, row.customer_last_name)
        else:
            names = User.objects.values_list("first_name", "last_name").get(pk=row.customer_id)
        name = " ".join(part.strip() for part in names if part.strip())
        if name:
            result["customer_name"] = name
    actions = []
    if result["state"] == State.HELD and customer:
        actions = ["release"]
    elif result["state"] == State.CONFIRMED and services.prep_start(row) > now:
        actions = ["cancel"]
        pending = (
            row.has_pending_change
            if hasattr(row, "has_pending_change")
            else row.changes.filter(state=ChangeState.PENDING, deadline__gt=now).exists()
        )
        if not pending:
            actions.append("request")
    localized = get_language() == "fa"
    return {
        **result,
        "tenant_id": row.tenant_id,
        "tenant_label": row.tenant_label,
        "participant_role": "CUSTOMER" if customer else "PROVIDER",
        "original_starts_at": row.original_starts_at,
        "hold_expires_at": row.hold_expires_at if result["state"] == State.HELD else None,
        "has_request_history": row.confirmed_at is not None,
        "checkout_supported": row.admission_mode == AdmissionMode.CHECKOUT
        and row.customer_id == actor.pk,
        "total_tomans": row.total_tomans,
        "price_unit": row.price_unit,
        "deposit_policy": row.deposit_policy,
        "items": [
            {
                "name": item.name_fa if localized else item.name,
                "description": item.description_fa if localized else item.description,
                "price_tomans": item.price_tomans,
                "duration_minutes": item.duration_minutes,
            }
            for item in row.items.all()
        ],
        "allowed_actions": actions,
    }


def change_output(row, actor, revision, now):
    row.is_proposer = row.proposer_id == actor.pk
    row.revision = revision
    if row.state == ChangeState.PENDING and row.deadline <= now:
        row.state = ChangeState.EXPIRED
    return ChangeOutput(row).data


def participant(identifier, user):
    row = Booking.objects.filter(Q(customer=user) | Q(provider=user), pk=identifier).first()
    if row is None:
        tenants.fail("not_found", 404)
    return row


class BookingPage(CursorPagination):
    page_size = 25
    ordering = ("starts_at", "id")


class ChangePage(BookingPage):
    ordering = ("-created_at", "-id")


BUDGETS = {"holds": (12, 120, 600), "writes": (30, 180, 600), "history": (120, 600, 3000)}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201])
FILTERS = [
    OpenApiParameter("from", OpenApiTypes.DATE),
    OpenApiParameter("to", OpenApiTypes.DATE),
    OpenApiParameter("view", str),
    OpenApiParameter("provider", OpenApiTypes.UUID),
    OpenApiParameter("state", str),
    tenant_api.CURSOR,
]


class BookingView(tenant_api.PrivateView):
    def check_permissions(self, request):
        super().check_permissions(request)
        if request.method in ("GET", "HEAD", "POST"):
            group = "history" if request.method != "POST" else "writes"
            if isinstance(self, HoldView) and request.method == "POST":
                group = "holds"
            require_budget_for(
                request, namespace="bookings", operation=group, limits=BUDGETS[group]
            )

    def get_exception_handler(self):
        def handle(error, context):
            if isinstance(error, ValidationError):
                return Response(
                    error_body(
                        "validation_error",
                        fields=dict(validation_fields(error.get_codes())),
                    ),
                    status=400,
                )
            if isinstance(error, DatabaseError):
                error = tenants.TenantError("booking_check_unavailable", 503, retry_after=1)
            return tenant_api.api_exception(error, context)

        return handle


def _locale():
    return "fa" if get_language() == "fa" else "en"


def _booking_response(booking, user, status=200):
    return tenant_api.with_revision(
        BookingOutput(detail(booking, user, services.now_db())).data,
        booking,
        status,
    )


class HoldView(BookingView):
    @tenant_api.schema(BookingOutput, HoldInput, key=True, query=(ETAG,), status=201, replay=True)
    def post(self, request, tenant_id, provider_id):
        data = data_for(HoldInput, request.data)
        key = tenant_api.idempotency_key(request)
        booking, replay = services.retry_command(
            lambda: services.create_hold(
                request, tenant_id, provider_id, data, key, locale=_locale()
            )
        )
        return _booking_response(booking, request.user, 200 if replay else 201)


class DetailView(BookingView):
    @tenant_api.schema(BookingOutput, query=(ETAG,))
    def get(self, request, booking_id):
        return _booking_response(participant(booking_id, request.user), request.user)


def filter_rows(rows, data, now):
    state_views = {State.CANCELLED: "cancelled", State.HELD: "held", State.EXPIRED: "expired"}
    view = data.get("view", state_views.get(data.get("state"), "upcoming"))
    if view == "held":
        rows = rows.filter(state=State.HELD, hold_expires_at__gt=now)
    elif view == "expired":
        rows = rows.filter(Q(state=State.EXPIRED) | Q(state=State.HELD, hold_expires_at__lte=now))
    elif view == "cancelled":
        rows = rows.filter(state=State.CANCELLED)
    elif view == "past":
        rows = rows.filter(state=State.CONFIRMED, ends_at__lte=now)
    else:
        rows = rows.filter(state=State.CONFIRMED, ends_at__gt=now)
    if "state" in data and view != "expired":
        rows = rows.filter(state=data["state"])
    elif "state" in data and data["state"] != State.EXPIRED:
        rows = rows.none()
    if "provider" in data:
        rows = rows.filter(staff_profile_id=data["provider"])
    if "from" in data:
        return rows.filter(
            starts_at__lt=engine.midnight(data["to"]),
            ends_at__gt=engine.midnight(data["from"]),
        )
    if view == "held":
        return rows
    today = engine.local_date(now)
    if view in ("past", "expired", "cancelled"):
        return rows.filter(ends_at__gt=engine.midnight(today - timedelta(days=30)))
    return rows.filter(starts_at__lt=engine.midnight(today + timedelta(days=30)))


class HistoryView(BookingView):
    pagination_class = BookingPage
    query_fields = ("from", "to", "view", "provider", "state", "cursor")
    role = "customer"

    def history(self, request):
        now = services.now_db()
        data = data_for(BookingFilters, request.query_params, now)
        rows = Booking.objects.filter(**{self.role: request.user}).prefetch_related("items")
        rows = rows.annotate(
            has_pending_change=Exists(
                BookingChangeRequest.objects.filter(
                    booking_id=OuterRef("pk"), state=ChangeState.PENDING, deadline__gt=now
                )
            )
        )
        if self.role == "provider":
            rows = rows.filter(confirmed_at__isnull=False).annotate(
                customer_first_name=F("customer__first_name"),
                customer_last_name=F("customer__last_name"),
            )
        page = self.paginate_queryset(filter_rows(rows, data, now))
        return self.get_paginated_response(
            BookingOutput(
                [detail(row, request.user, now) for row in page],
                many=True,
            ).data
        )


class CustomerHistory(HistoryView):
    @tenant_api.schema(BookingOutput(many=True), query=FILTERS)
    def get(self, request):
        return self.history(request)


class ProviderHistory(HistoryView):
    role = "provider"

    @tenant_api.schema(BookingOutput(many=True), query=FILTERS)
    def get(self, request):
        return self.history(request)


class TenantHistory(HistoryView):
    @tenant_api.schema(SummaryOutput(many=True), query=FILTERS)
    def get(self, request, tenant_id):
        tenant, member = tenants.workspace(request, tenant_id, tenants.OPERATORS, restricted=True)
        now = services.now_db()
        data = data_for(BookingFilters, request.query_params, now)
        rows = Booking.objects.filter(tenant=tenant, confirmed_at__isnull=False).select_related(
            "provider"
        )
        if member.role == Role.MANAGER:
            eligible = tenants.scoped_members(tenant, member).filter(status=MemberStatus.ACTIVE)
            rows = rows.filter(staff_profile_id__in=eligible.values("pk"))
        page = self.paginate_queryset(filter_rows(rows, data, now))
        return self.get_paginated_response(
            SummaryOutput(
                [
                    summary(row, now, actor=request.user, recovery=member.role == Role.OWNER)
                    for row in page
                ],
                many=True,
            ).data
        )


class CommandView(BookingView):
    action = ""

    def apply(self, request, booking_id, *, serializer=EmptyInput, change_id=None, tenant_id=None):
        data = data_for(serializer, request.data)
        revision = tenant_api.revision(request)
        key = tenant_api.idempotency_key(request)
        return services.retry_command(
            lambda: services.change_booking(
                request,
                booking_id,
                self.action,
                data,
                revision,
                key,
                locale=_locale(),
                change_id=change_id,
                tenant_id=tenant_id,
            )
        )


class AppointmentAction(CommandView):
    @tenant_api.schema(BookingOutput, EmptyInput, version=True, key=True, query=(ETAG,))
    def post(self, request, booking_id):
        booking, _, _ = self.apply(request, booking_id)
        return _booking_response(booking, request.user)


class RecoveryView(CommandView):
    action = "recover"

    @tenant_api.schema(SummaryOutput, EmptyInput, version=True, key=True, query=(ETAG,))
    def post(self, request, tenant_id, booking_id):
        booking, _, _ = self.apply(request, booking_id, tenant_id=tenant_id)
        return tenant_api.with_revision(
            SummaryOutput(summary(booking, services.now_db())).data, booking
        )


class ChangeView(CommandView):
    action = "request"
    pagination_class = ChangePage
    query_fields = ("cursor",)

    @tenant_api.schema(ChangeOutput(many=True), query=(tenant_api.CURSOR, ETAG))
    def get(self, request, booking_id):
        booking = participant(booking_id, request.user)
        if booking.confirmed_at is None:
            tenants.fail("not_found", 404)
        rows = BookingChangeRequest.objects.filter(booking=booking)
        now = services.now_db()
        response = self.get_paginated_response(
            [
                change_output(row, request.user, booking.revision, now)
                for row in self.paginate_queryset(rows)
            ]
        )
        response["ETag"] = f'"{booking.revision}"'
        return response

    @tenant_api.schema(
        ChangeOutput, ChangeInput, version=True, key=True, query=(ETAG,), status=201, replay=True
    )
    def post(self, request, booking_id):
        booking, change, replay = self.apply(request, booking_id, serializer=ChangeInput)
        result = change_output(change, request.user, booking.revision, services.now_db())
        return tenant_api.with_revision(result, booking, 200 if replay else 201)


class ChangeDecision(CommandView):
    action = "decide"

    @tenant_api.schema(ChangeOutput, DecisionInput, version=True, key=True, query=(ETAG,))
    def post(self, request, booking_id, change_id):
        booking, change, _ = self.apply(
            request, booking_id, serializer=DecisionInput, change_id=change_id
        )
        return tenant_api.with_revision(
            change_output(change, request.user, booking.revision, services.now_db()), booking
        )


class ChangeWithdraw(CommandView):
    action = "withdraw"

    @tenant_api.schema(ChangeOutput, EmptyInput, version=True, key=True, query=(ETAG,))
    def post(self, request, booking_id, change_id):
        booking, change, _ = self.apply(request, booking_id, change_id=change_id)
        return tenant_api.with_revision(
            change_output(change, request.user, booking.revision, services.now_db()), booking
        )
