"""Explicit, read-only owner projections with bounded related records."""

from datetime import timedelta

from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.models import (
    OwnerIdentity,
    PlatformSupportGrant,
    PlatformSupportGrantEvent,
    SupportGrantStatus,
    User,
)
from apps.accounts.services.owner_identity import projection as identity_projection
from apps.accounts.support import now_db
from apps.bookings.models import Booking, BookingChangeRequest, BookingEvent
from apps.bookings.models import State as BookingState
from apps.payments.models import PaymentAttempt, PaymentIntent, Purpose, ReconciliationCase
from apps.payments.models import State as PaymentState
from apps.reports import financial, platform
from apps.reports.api import (
    PERIOD_QUERY,
    money_strings,
    page_data,
    report_budget,
    snapshot,
    uuid_filter,
)
from apps.reports.filters import Period, PeriodInput, period_from
from apps.reports.support import customer_profile, operational_resources, tenant_profile
from apps.tenants import media as tenant_media
from apps.tenants import payout
from apps.tenants.api import api_exception, query_params
from apps.tenants.models import Tenant, TenantPayoutAccount, TenantStatus
from apps.tenants.publication import publishable_tenants
from apps.tickets.assignment import eligible_accounts, workload
from apps.tickets.models import Ticket
from apps.tickets.selectors import effective_status
from apps.wallets.models import DepositReservation, Wallet
from apps.wallets.selectors import balances

from .authentication import OwnerAPI


class DirectoryPage(serializers.Serializer):
    evaluated_at = serializers.DateTimeField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = serializers.ListField(child=serializers.DictField())


class DashboardOutput(serializers.Serializer):
    period = serializers.DictField()
    evaluated_at = serializers.DateTimeField()
    accounts = serializers.DictField()
    tenants = serializers.DictField()
    bookings = serializers.DictField()
    booking_series = serializers.ListField(child=serializers.DictField())
    tickets = serializers.DictField()
    support = serializers.DictField()
    payments = serializers.DictField()
    compensation = serializers.DictField()


class Dashboard(OwnerAPI):
    @extend_schema(parameters=[PeriodInput], responses=DashboardOutput)
    def get(self, request):
        params = query_params(request, *PERIOD_QUERY)
        report_budget(request, "backoffice-dashboard", (20, 100, 600))
        with snapshot():
            now = now_db()
            return Response(platform.dashboard(period_from(params, now), now))


def _choice(params, name, choices):
    value = params.get(name)
    if value is not None and value not in choices:
        raise serializers.ValidationError({name: ["Invalid filter."]})
    return value


def _account_id(params, key):
    value = params.get(key)
    if value is None:
        return None
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > 19
        or not 1 <= int(value) < 2**63
    ):
        raise serializers.ValidationError({key: ["Invalid account identifier."]})
    return int(value)


def _search(params):
    term = params.get("q", "").strip()
    if "q" in params and not 1 <= len(term) <= 120:
        raise serializers.ValidationError({"q": ["Use 1–120 characters."]})
    return term


def _history_period(params, now):
    if "from" not in params and "to" not in params:
        return period_from({}, now)
    try:
        start, end = parse_date(params.get("from", "")), parse_date(params.get("to", ""))
        if (
            start is None
            or end is None
            or not 1 <= start.year < 9999
            or not timedelta(days=1) <= end - start <= timedelta(days=366)
        ):
            raise ValueError
        return Period("custom", start, end)
    except ValueError:
        raise serializers.ValidationError(
            {"from": ["Supply an inclusive start and exclusive end within 366 dates."]}
        ) from None


CUSTOMER_FIELDS = (
    "id",
    "first_name",
    "last_name",
    "email",
    "phone_number",
    "is_active",
    "retired_at",
)
BOOKING_FIELDS = (
    "id",
    "tenant_id",
    "customer_id",
    "provider_id",
    "state",
    "starts_at",
    "ends_at",
    "confirmed_at",
    "admission_mode",
    "total_tomans",
    "price_unit",
    "verified_deposit_tomans",
)
PAYMENT_FIELDS = (
    "id",
    "tenant_id",
    "payer_id",
    "booking_id",
    "wallet_id",
    "purpose",
    "amount_tomans",
    "price_unit",
    "created_at",
)


def _customer_values(rows):
    return rows.annotate(
        user_id=F("pk"),
        email_verified=Q(email__isnull=False, email_verified_at__isnull=False),
        phone_verified=Q(phone_number__isnull=False, phone_verified_at__isnull=False),
        city=F("userlocationpreference__city__name"),
        region=F("userlocationpreference__city__region__name"),
    ).values(*CUSTOMER_FIELDS, "user_id", "email_verified", "phone_verified", "city", "region")


def _bookings(rows):
    return rows.values(*BOOKING_FIELDS)


def _payments(rows):
    latest = PaymentAttempt.objects.filter(intent_id=OuterRef("pk")).order_by("-created_at", "-id")
    return rows.annotate(attempt_state=Subquery(latest.values("state")[:1])).values(
        *PAYMENT_FIELDS, "attempt_state"
    )


def _support(rows, now):
    grants = workload(PlatformSupportGrant.objects.filter(pk=OuterRef("pk")), now)
    return rows.annotate(
        user_id=F("pk"),
        eligible=Exists(eligible_accounts().filter(pk=OuterRef("pk"))),
        status=F("platformsupportgrant__status"),
        revision=F("platformsupportgrant__revision"),
        accepting_tickets=F("platformsupportgrant__assignment_preference__accepting_tickets"),
        preference_revision=F("platformsupportgrant__assignment_preference__revision"),
        active_workload=Subquery(grants.values("active_workload")[:1]),
    ).values(
        "id",
        "user_id",
        "first_name",
        "last_name",
        "email",
        "eligible",
        "status",
        "revision",
        "accepting_tickets",
        "preference_revision",
        "active_workload",
    )


def _support_row(row):
    row["accepting_tickets"] = row["accepting_tickets"] is not False
    for field in ("revision", "preference_revision", "active_workload"):
        row[field] = row[field] or 0
    return row


class DirectorySchema(AutoSchema):
    def get_operation_id(self):
        return super().get_operation_id() + "_list"


class Directory(OwnerAPI):
    kind = ""
    schema = DirectorySchema()

    @extend_schema(responses=DirectoryPage)
    def get(self, request):
        report_budget(request, "backoffice-directory", (20, 100, 600))
        now = now_db()
        project = None
        if self.kind in ("customers", "support-members"):
            allowed = ("eligible",) if self.kind == "support-members" else ()
            params = query_params(request, "q", "status", "cursor", *allowed)
            rows = User.objects.all()
            if term := _search(params):
                if term.isascii() and term.isdecimal():
                    rows = rows.filter(pk=_account_id({"id": term}, "id"))
                elif len(term) >= 3:
                    rows = rows.filter(
                        Q(first_name__istartswith=term) | Q(last_name__istartswith=term)
                    )
                else:
                    raise serializers.ValidationError({"q": ["Enter at least three characters."]})
            position = "user_id"
            if self.kind == "customers":
                rows = _customer_values(rows)
                status = _choice(params, "status", ("ACTIVE", "INACTIVE", "RETIRED"))
                if status:
                    rows = (
                        rows.filter(is_active=True)
                        if status == "ACTIVE"
                        else rows.filter(is_active=False, retired_at__isnull=status == "INACTIVE")
                    )
            else:
                rows = _support(rows, now)
                status = _choice(params, "status", SupportGrantStatus.values)
                eligible_filter = _choice(params, "eligible", ("true", "false"))
                if status:
                    rows = rows.filter(status=status)
                if eligible_filter:
                    rows = rows.filter(eligible=eligible_filter == "true")
                if not term and not eligible_filter:
                    rows = rows.filter(status__isnull=False)
                project = _support_row
        elif self.kind == "tenants":
            params = query_params(request, "q", "status", "cursor")
            rows = Tenant.objects.all()
            if term := _search(params):
                try:
                    identifier = serializers.UUIDField().run_validation(term)
                except serializers.ValidationError:
                    if len(term) < 3:
                        raise serializers.ValidationError(
                            {"q": ["Enter at least three characters."]}
                        ) from None
                    rows = rows.filter(name__istartswith=term)
                else:
                    rows = rows.filter(id=identifier)
            if status := _choice(params, "status", TenantStatus.values):
                rows = rows.filter(status=status)
            rows = rows.annotate(
                published=Exists(publishable_tenants().filter(pk=OuterRef("pk")))
            ).values(
                "id",
                "name",
                "status",
                "mode",
                "created_at",
                "published",
            )
            position = "created_at"
        elif self.kind == "bookings":
            params = query_params(
                request, "id", "tenant_id", "customer_id", "state", "from", "to", "cursor"
            )
            rows = Booking.objects.all()
            for field in ("id", "tenant_id"):
                if value := uuid_filter(params, field):
                    rows = rows.filter(**{field: value})
            if account := _account_id(params, "customer_id"):
                rows = rows.filter(customer_id=account)
            if state := _choice(params, "state", BookingState.values):
                rows = rows.filter(state=state)
            if "from" in params or "to" in params:
                lower, upper = _history_period(params, now).bounds
                rows = rows.filter(starts_at__gte=lower, starts_at__lt=upper)
            rows, position = _bookings(rows), "starts_at"
        elif self.kind == "payments":
            params = query_params(
                request,
                "id",
                "tenant_id",
                "payer_id",
                "purpose",
                "attempt_state",
                "from",
                "to",
                "cursor",
            )
            rows = PaymentIntent.objects.all()
            for field in ("id", "tenant_id"):
                if value := uuid_filter(params, field):
                    rows = rows.filter(**{field: value})
            if account := _account_id(params, "payer_id"):
                rows = rows.filter(payer_id=account)
            if purpose := _choice(params, "purpose", Purpose.values):
                rows = rows.filter(purpose=purpose)
            if "from" in params or "to" in params:
                lower, upper = _history_period(params, now).bounds
                rows = rows.filter(created_at__gte=lower, created_at__lt=upper)
            rows, position = _payments(rows), "created_at"
            if state := _choice(params, "attempt_state", PaymentState.values):
                rows = rows.filter(attempt_state=state)
        else:
            params = query_params(request, "id", "kind", "account_id", "tenant_id", "cursor")
            rows = Wallet.objects.all()
            for field in ("id", "tenant_id"):
                if value := uuid_filter(params, field):
                    rows = rows.filter(**{field: value})
            if account := _account_id(params, "account_id"):
                rows = rows.filter(user_id=account)
            if kind := _choice(params, "kind", ("PERSONAL", "TENANT")):
                rows = rows.filter(user_id__isnull=kind == "TENANT")
            rows, position = (
                rows.annotate(uuid_id=F("pk")).values("id", "uuid_id", "user_id", "tenant_id"),
                "uuid_id",
            )
        return Response(
            {
                "evaluated_at": now,
                **page_data(request, rows, position, bound_scope=self.kind, project=project),
            }
        )


class DirectoryDetail(OwnerAPI):
    kind = ""

    def get_exception_handler(self):
        return api_exception

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, identifier):
        query_params(request)
        report_budget(request, "backoffice-directory", (20, 100, 600))
        now = now_db()
        if self.kind == "customers":
            row = get_object_or_404(User, pk=identifier)
            profile = customer_profile(row)
            wallet = Wallet.objects.filter(user=row).first()
            result = {"profile": profile, "wallet": _balances(wallet, now)}
        elif self.kind == "tenants":
            row = get_object_or_404(Tenant.objects.select_related("location__city"), pk=identifier)
            profile, owner = tenant_profile(row)
            identity = OwnerIdentity.objects.filter(user=owner.user).first()
            account = TenantPayoutAccount.objects.filter(tenant=row).first()
            wallet = Wallet.objects.filter(tenant=row).first()
            result = {
                "profile": profile,
                "revision": row.revision,
                "wallet": _balances(wallet, now, owner.user_id),
                "published": publishable_tenants().filter(pk=row.pk).exists(),
                "owner_identity": identity_projection(owner.user, identity),
                "payout": payout.projection(row, account),
                "images": list(row.images.values("id")[:25]),
            }
        elif self.kind == "bookings":
            row = get_object_or_404(Booking.objects.prefetch_related("items"), pk=identifier)
            fields = _bookings(Booking.objects.filter(pk=row.pk)).get()
            result = money_strings(fields) | {
                "services": [
                    money_strings(
                        {
                            "id": item.pk,
                            "name": item.name,
                            "name_fa": item.name_fa,
                            "price_tomans": item.price_tomans,
                            "duration_minutes": item.duration_minutes,
                        }
                    )
                    for item in row.items.all()
                ]
            }
        elif self.kind == "payments":
            result = money_strings(
                get_object_or_404(_payments(PaymentIntent.objects.all()), pk=identifier)
            )
        elif self.kind == "support-members":
            result = _support_row(
                get_object_or_404(_support(User.objects.all(), now), pk=identifier)
            )
        else:
            wallet = get_object_or_404(Wallet, pk=identifier)
            result = {
                "id": wallet.pk,
                "account_id": wallet.user_id,
                "tenant_id": wallet.tenant_id,
                "balances": _balances(wallet, now),
            }
        return Response({"evaluated_at": now, **result})


def _balances(wallet, now, owner_id=None):
    if wallet is None:
        return None
    return money_strings(
        balances(wallet, owner_id=owner_id, evaluated_at=now, include_payout=False)
    )


class Related(OwnerAPI):
    kind = ""

    @extend_schema(responses=DirectoryPage)
    def get(self, request, identifier, resource):
        params = query_params(request, "cursor", "from", "to", "staff_id")
        report_budget(request, "backoffice-directory", (20, 100, 600))
        now = now_db()
        period = _history_period(params, now)
        if "staff_id" in params and resource != "scheduling":
            raise serializers.ValidationError({"staff_id": ["Filter unavailable."]})
        project = None
        if self.kind in ("customers", "tenants"):
            customer = self.kind == "customers"
            target = get_object_or_404(User if customer else Tenant, pk=identifier)
            owner_filter = {"user" if customer else "tenant": target}
            if resource == "bookings":
                rows, position = (
                    _bookings(
                        Booking.objects.filter(**{"customer" if customer else "tenant": target})
                    ),
                    "starts_at",
                )
            elif resource == "payments":
                rows, position = (
                    _payments(
                        PaymentIntent.objects.filter(**{"payer" if customer else "tenant": target})
                    ),
                    "created_at",
                )
            elif resource in ("wallet", "compensation"):
                wallet = Wallet.objects.filter(**owner_filter).first()
                rows, position = financial.wallet_history(
                    wallet, period, resource, investigation=True
                )
            elif resource == "tickets" and customer:
                rows, position = (
                    Ticket.objects.filter(submitted_by=target).values(
                        "id", "category", "status", "auto_close_at", "created_at"
                    ),
                    "created_at",
                )

                def project(row):
                    return row | {
                        "status": effective_status(row["status"], row["auto_close_at"], now)
                    }
            elif not customer and resource in ("members", "services", "scheduling"):
                result = operational_resources(target, resource, uuid_filter(params, "staff_id"))
                if resource == "scheduling":
                    return Response({"evaluated_at": now, **result})
                rows, position = result
            else:
                raise Http404
        elif self.kind == "bookings":
            booking = get_object_or_404(Booking, pk=identifier)
            if resource == "events":
                rows, position = (
                    BookingEvent.objects.filter(booking=booking).values(
                        "id",
                        "kind",
                        "recorded_at",
                        "previous_state",
                        "next_state",
                        "actor_id",
                        "previous_start",
                        "next_start",
                        "financial_action",
                        "receipt_amount_tomans",
                    ),
                    "recorded_at",
                )
            elif resource == "change-requests":
                rows, position = (
                    BookingChangeRequest.objects.filter(booking=booking).values(
                        "id",
                        "kind",
                        "state",
                        "created_at",
                    ),
                    "created_at",
                )
            else:
                raise Http404
        elif self.kind == "payments":
            intent = get_object_or_404(PaymentIntent, pk=identifier)
            if resource == "attempts":
                rows = financial.payment_history(
                    PaymentIntent.objects.filter(pk=intent.pk), period, investigation=True
                )
                position = "created_at"
            elif resource == "reconciliation":
                rows, position = (
                    ReconciliationCase.objects.filter(attempt__intent=intent).values(
                        "id",
                        "attempt_id",
                        "reason",
                        "opened_at",
                        "resolved_at",
                    ),
                    "opened_at",
                )
            else:
                raise Http404
        elif self.kind == "support-members" and resource == "grant-history":
            target = get_object_or_404(User, pk=identifier)
            rows, position = (
                PlatformSupportGrantEvent.objects.filter(grant_id=target.pk).values(
                    "id",
                    "actor_id",
                    "revision",
                    "previous_status",
                    "status",
                    "occurred_at",
                ),
                "occurred_at",
            )
        elif self.kind == "wallets":
            wallet = get_object_or_404(Wallet, pk=identifier)
            if resource == "reservations":
                scope = (
                    Q(booking__tenant_id=wallet.tenant_id)
                    if wallet.tenant_id
                    else Q(booking__customer_id=wallet.user_id)
                )
                rows, position = (
                    DepositReservation.objects.filter(scope)
                    .annotate(id=F("pk"), amount_tomans=F("origin__amount_tomans"))
                    .values(
                        "id",
                        "booking_id",
                        "state",
                        "amount_tomans",
                        "appointment_ends_at",
                        "release_at",
                    ),
                    "release_at",
                )
            elif resource in ("transactions", "compensation"):
                rows, position = financial.wallet_history(
                    wallet, period, resource, investigation=True
                )
            else:
                raise Http404
        else:
            raise Http404

        if "from" in params or "to" in params:
            start, end = period.bounds
            rows = rows.filter(**{position + "__gte": start, position + "__lt": end})
        return Response(
            {
                "evaluated_at": now,
                **page_data(
                    request,
                    rows,
                    position,
                    bound_scope=f"{self.kind}:{identifier}:{resource}",
                    project=project,
                ),
            }
        )


class TenantImage(OwnerAPI):
    @extend_schema(responses={(200, "image/webp"): bytes})
    def get(self, request, identifier, image_id):
        query_params(request)
        tenant = get_object_or_404(Tenant, pk=identifier)
        try:
            return tenant_media.image_response(tenant_media.image_for(tenant, image_id))
        except payout.TenantError:
            raise Http404 from None
