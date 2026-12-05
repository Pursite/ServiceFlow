from contextlib import contextmanager
from uuid import UUID

from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Q
from django.http import Http404
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.security.request_budgets import consume
from apps.accounts.support import now_db
from apps.bookings.models import Booking
from apps.common.private_api import PrivateAPI
from apps.tenants.api import api_exception, query_params
from apps.tenants.models import MemberStatus, Role
from apps.tenants.services import OPERATORS, scoped_members, workspace
from apps.wallets.models import Wallet

from . import financial, selectors
from .filters import PeriodInput, period_from

PERIOD_QUERY = ("period", "anchor", "start", "end")
HISTORY_KINDS = ("bookings", "payments", "wallet", "compensation")
PAGE_SIZE = 25


class ReportOutput(serializers.Serializer):
    period = serializers.JSONField()
    timezone = serializers.CharField()
    evaluated_at = serializers.DateTimeField()
    data_scope = serializers.CharField()
    metrics = serializers.JSONField()
    series = serializers.JSONField()
    breakdowns = serializers.JSONField()
    financial = serializers.JSONField(required=False)


class ReportHistoryOutput(serializers.Serializer):
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = serializers.ListField(child=serializers.DictField())


@contextmanager
def snapshot():
    outer = connection.in_atomic_block
    with transaction.atomic():
        if not outer:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '5s'")
        yield


def report_budget(request, operation, limits):
    consume(request, namespace="reports", operation=operation, limits=limits, window=60)


def uuid_filter(params, field):
    if field not in params:
        return None
    try:
        if len(params[field]) != 36:
            raise ValueError
        return UUID(params[field])
    except ValueError:
        raise serializers.ValidationError({field: ["Invalid identifier."]}) from None


def _position(value, field):
    if field in ("author_id", "user_id"):
        return int(value)
    if field == "uuid_id":
        return UUID(value)
    return parse_datetime(value)


def page_data(request, rows, position, *, bound_scope, project=None):
    token = request.query_params.get("cursor")
    scope = [
        bound_scope,
        request.path,
        request.user.pk,
        sorted([key, value] for key, value in request.query_params.items() if key != "cursor"),
    ]
    descending = position not in ("author_id", "user_id", "uuid_id")
    key = "id" if descending else position
    if token is not None:
        try:
            if len(token) > 1024:
                raise ValueError
            saved, stamp, identifier = signing.loads(
                token, salt="serviceflow.reports.cursor.v1", max_age=3600
            )
            point = _position(stamp, position)
            if saved != scope or point is None:
                raise ValueError
            if descending:
                rows = rows.filter(
                    Q(**{position + "__lt": point})
                    | Q(
                        **{
                            position: point,
                            "id__lt": int(identifier)
                            if identifier.isdecimal()
                            else UUID(identifier),
                        }
                    )
                )
            else:
                rows = rows.filter(**{position + "__gt": point})
        except signing.BadSignature, TypeError, ValueError, OverflowError:
            raise serializers.ValidationError({"cursor": ["Invalid cursor."]}) from None
    order = ("-" + position, "-id") if descending else (position,)
    values = list(rows.order_by(*order)[: PAGE_SIZE + 1])
    next_token = None
    if len(values) > PAGE_SIZE:
        values.pop()
        last = values[-1]
        point = last[position]
        point = point.isoformat() if descending else str(point)
        next_token = signing.dumps(
            [scope, point, str(last[key])], salt="serviceflow.reports.cursor.v1", compress=True
        )
    items = [project(row) if project else money_strings(row) for row in values]
    return {"next": next_token, "previous": None, "results": items}


def money_strings(row):
    return {
        name: str(value) if name.endswith("_tomans") and value is not None else value
        for name, value in row.items()
    }


def build_scope(request, mode, params, tenant_id):
    requested_tenant = uuid_filter(params, "tenant_id")
    if mode == "provider":
        if requested_tenant is None:
            raise serializers.ValidationError({"tenant_id": ["Supply one tenant."]})
        rows = Booking.objects.filter(provider_id=request.user.pk, tenant_id=requested_tenant)
        if (
            not rows.filter(confirmed_at__isnull=False).exists()
            and not request.user.tenant_memberships.filter(
                tenant_id=requested_tenant,
                status=MemberStatus.ACTIVE,
                staff__isnull=False,
            ).exists()
        ):
            raise Http404
        return rows, requested_tenant, None
    if mode == "customer":
        rows = Booking.objects.filter(customer_id=request.user.pk)
        if requested_tenant:
            rows = rows.filter(tenant_id=requested_tenant)
        return rows, requested_tenant, None
    tenant, member = workspace(request, tenant_id, OPERATORS, restricted=True)
    rows = Booking.objects.filter(tenant=tenant)
    staff_scope = scoped_members(tenant, member)
    if member.role == Role.MANAGER:
        staff_scope = staff_scope.filter(status=MemberStatus.ACTIVE)
        rows = rows.filter(staff_profile_id__in=staff_scope.values("pk"))
    if staff_id := uuid_filter(params, "staff_id"):
        if not staff_scope.filter(pk=staff_id, staff__isnull=False).exists():
            raise Http404
        rows = rows.filter(staff_profile_id=staff_id)
    if service_id := uuid_filter(params, "service_id"):
        from apps.bookings.models import BookingItem

        rows = rows.filter(
            pk__in=BookingItem.objects.filter(tenant=tenant, service_id=service_id).values(
                "booking_id"
            )
        )
    return rows, tenant_id, member


class Report(PrivateAPI):
    mode = "customer"
    history = False
    serializer_class = ReportOutput

    def get_exception_handler(self):
        return api_exception

    def params(self, request):
        scope = ("staff_id", "service_id") if self.mode == "tenant" else ("tenant_id",)
        return query_params(
            request, *PERIOD_QUERY, *scope, *(("kind", "cursor") if self.history else ())
        )

    def financial_scope(self, request, tenant_id, member):
        if self.mode == "customer":
            return (
                financial.customer_intents(request.user.pk, tenant_id),
                Wallet.objects.filter(user=request.user).first(),
            )
        if member is not None and member.role == Role.OWNER:
            from apps.payments.models import PaymentIntent

            return (
                PaymentIntent.objects.filter(tenant_id=tenant_id),
                Wallet.objects.filter(tenant_id=tenant_id).first(),
            )
        raise PermissionDenied

    @extend_schema(parameters=[PeriodInput], responses={200: ReportOutput})
    def get(self, request, tenant_id=None):
        params = self.params(request)
        report_budget(
            request,
            "history" if self.history else "summary",
            (40, 160, 800) if self.history else (20, 100, 600),
        )
        with snapshot():
            now = now_db()
            period = period_from(params, now)
            scope, tenant_id, member = build_scope(request, self.mode, params, tenant_id)
            if self.history:
                return self.history_response(request, params, period, scope, tenant_id, member)
            metrics, series, breakdowns = selectors.booking_summary(
                scope,
                period,
                now,
                request.LANGUAGE_CODE,
                business=self.mode == "tenant",
                provider=self.mode == "provider",
            )
            result = {
                "period": period.as_dict(),
                "evaluated_at": now,
                "timezone": "Asia/Tehran",
                "data_scope": self.mode,
                "metrics": metrics,
                "series": series,
                "breakdowns": breakdowns,
            }
            if self.mode == "customer" or (member and member.role == Role.OWNER):
                intents, wallet = self.financial_scope(request, tenant_id, member)
                result["financial"] = {
                    "payments": financial.payment_summary(intents, period),
                    "wallet": financial.wallet_summary(
                        wallet,
                        period,
                        now,
                        owner_id=request.user.pk if member else None,
                        tenant_id=tenant_id,
                    ),
                }
            return Response(self.serializer_class(result).data)

    def history_response(self, request, params, period, scope, tenant_id, member):
        kind = params.get("kind", "bookings")
        if kind not in HISTORY_KINDS:
            raise serializers.ValidationError({"kind": ["Invalid history type."]})
        if kind == "bookings":
            rows = selectors.booking_history(selectors.appointment_rows(scope, period))
            position = "starts_at"
        else:
            intents, wallet = self.financial_scope(request, tenant_id, member)
            if kind == "payments":
                rows, position = financial.payment_history(intents, period), "created_at"
            else:
                rows, position = financial.wallet_history(wallet, period, kind, tenant_id=tenant_id)
        scope_key = (
            f"{self.mode}:{tenant_id}:{member.role if member else ''}:{period.start}:{period.end}"
        )
        return Response(page_data(request, rows, position, bound_scope=scope_key))


class ReportHistory(Report):
    history = True

    @extend_schema(parameters=[PeriodInput], responses={200: ReportHistoryOutput})
    def get(self, request, tenant_id=None):
        return super().get(request, tenant_id)
