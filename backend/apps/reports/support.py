"""Case-scoped support investigation. Successful reads leave no activity records."""

from django.core import signing
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils.crypto import salted_hmac
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.api.support import strict_data
from apps.accounts.support import now_db, require_session
from apps.bookings.models import Booking, BookingEvent
from apps.catalog.models import MEDICAL_CATEGORY, StaffService
from apps.common.private_api import PrivateAPI
from apps.locations.models import UserLocationPreference
from apps.payments.models import PaymentIntent, ReconciliationCase
from apps.scheduling.models import DateOverrideInterval, SchedulingPolicy, TimeBlock, WeeklyInterval
from apps.tenants.api import query_params
from apps.tenants.models import Membership, Role, Tenant
from apps.tenants.publication import publishable_tenants
from apps.tickets.models import Ticket
from apps.tickets.selectors import effective_status, support_ticket
from apps.wallets.models import Wallet
from apps.wallets.selectors import balances

from . import financial, selectors
from .api import (
    PERIOD_QUERY,
    ReportHistoryOutput,
    money_strings,
    page_data,
    report_budget,
    uuid_filter,
)
from .filters import PeriodInput, period_from

PURPOSES = (
    "PAYMENT_REVIEW",
    "BOOKING_REVIEW",
    "ACCOUNT_REVIEW",
    "BUSINESS_COMPLAINT",
    "TECHNICAL_REVIEW",
)
SALT = "serviceflow.support.investigation.v2"


class ContextInput(serializers.Serializer):
    tenant_id = serializers.UUIDField()
    purpose = serializers.ChoiceField(choices=PURPOSES)


class ContextOutput(serializers.Serializer):
    context = serializers.CharField()
    expires_at = serializers.DateTimeField()


class Candidate(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class InvestigationOutput(serializers.Serializer):
    period = serializers.JSONField()
    evaluated_at = serializers.DateTimeField()
    profile = serializers.JSONField()
    wallet = serializers.JSONField(allow_null=True)
    operational = serializers.JSONField(required=False)


def case_tenants(ticket):
    bookings = Booking.objects.filter(customer_id=ticket.submitted_by_id, tenant_id=OuterRef("pk"))
    payments = PaymentIntent.objects.filter(
        payer_id=ticket.submitted_by_id,
        tenant_id=OuterRef("pk"),
        booking__isnull=False,
    )
    return Tenant.objects.filter(Exists(bookings) | Exists(payments))


def purpose_from(params):
    value = params.get("purpose")
    if value not in PURPOSES:
        raise serializers.ValidationError({"purpose": ["Choose an investigation purpose."]})
    return value


def signed_context(ticket, tenant_id, purpose, actor, grant, session):
    return signing.dumps(
        {
            "ticket": str(ticket.pk),
            "assignment": ticket.assignment_revision,
            "tenant": str(tenant_id),
            "purpose": purpose,
            "actor": actor.pk,
            "revision": grant.revision,
            "session": session_binding(session),
        },
        salt=SALT,
    )


def session_binding(session):
    return salted_hmac(SALT, session.session_key, algorithm="sha256").hexdigest()


def context_tenant(request, ticket, actor, grant, session, purpose):
    token = request.headers.get("X-Investigation-Context", "")
    try:
        if not token or len(token) > 1024:
            raise ValueError
        data = signing.loads(token, salt=SALT, max_age=900)
        if (
            data["ticket"] != str(ticket.pk)
            or data["assignment"] != ticket.assignment_revision
            or data["actor"] != actor.pk
            or data["revision"] != grant.revision
            or data["purpose"] != purpose
            or data["session"] != session_binding(session)
        ):
            raise ValueError
        from uuid import UUID

        tenant_id = UUID(data["tenant"])
    except signing.BadSignature, TypeError, KeyError, ValueError:
        raise Http404 from None
    return get_object_or_404(
        Tenant.objects.select_related("category", "location__city"), pk=tenant_id
    )


class TenantCandidates(PrivateAPI):
    @extend_schema(responses={200: Candidate(many=True)})
    def get(self, request, ticket_id):
        params = query_params(request, "purpose", "name", "tenant_id")
        purpose_from(params)
        report_budget(request, "support-discovery", (6, 30, 120))
        with transaction.atomic():
            _, grant, _ = require_session(request)
            ticket = support_ticket(grant, ticket_id, active=True)
            related = case_tenants(ticket)
            tenant_id = uuid_filter(params, "tenant_id")
            name = params.get("name", "").strip()
            if "name" in params and (tenant_id or not 3 <= len(name) <= 120):
                raise serializers.ValidationError(
                    {"name": ["Use a 3–120 character business name."]}
                )
            rows = related
            if tenant_id:
                rows = Tenant.objects.filter(pk=tenant_id)
            elif name:
                rows = Tenant.objects.filter(
                    Q(pk__in=related.values("pk")) | Q(pk__in=publishable_tenants().values("pk"))
                )
                rows = rows.filter(name__istartswith=name)
            return Response(Candidate(rows.order_by("name", "pk")[:10], many=True).data)


class TenantContext(PrivateAPI):
    @extend_schema(request=ContextInput, responses={200: ContextOutput})
    def post(self, request, ticket_id):
        query_params(request)
        report_budget(request, "support-discovery", (6, 30, 120))
        data = strict_data(request, ContextInput)
        with transaction.atomic():
            actor, grant, session = require_session(request)
            ticket = support_ticket(grant, ticket_id, active=True)
            target = get_object_or_404(Tenant, pk=data["tenant_id"])
            return Response(
                ContextOutput(
                    {
                        "context": signed_context(
                            ticket, target.pk, data["purpose"], actor, grant, session
                        ),
                        "expires_at": session.expire_date,
                    }
                ).data
            )


def customer_profile(user):
    location = (
        UserLocationPreference.objects.select_related("city__region").filter(user=user).first()
    )
    return {
        "account_id": user.pk,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "phone_number": user.phone_number,
        "email_verified": user.has_verified_email,
        "phone_verified": user.has_verified_phone,
        "active": user.is_active,
        "retired": bool(user.retired_at),
        "city": location.city.name if location else None,
        "region": location.city.region.name if location else None,
    }


def tenant_profile(tenant):
    owner = Membership.objects.select_related("user").get(tenant=tenant, role=Role.OWNER)
    location = getattr(tenant, "location", None)
    return {
        "id": tenant.pk,
        "name": tenant.name,
        "contact_phone": tenant.contact_phone,
        "public_email": tenant.public_email,
        "website": tenant.website,
        "moderation_code": tenant.moderation_code,
        "mode": tenant.mode,
        "status": tenant.status,
        "business_location": {
            "city": location.city.name,
            "address": location.address,
        }
        if location
        else None,
        "owner": customer_profile(owner.user),
    }, owner


def investigation_bookings(rows):
    # Customer identity and medical service details are absent from this projection.
    return selectors.booking_history(rows)


def operational_resources(tenant, resource, staff_id):
    if resource == "members":
        return Membership.objects.filter(tenant=tenant).values(
            "id",
            "role",
            "status",
            "user_id",
            "user__first_name",
            "user__last_name",
            "staff__display_name",
            "staff__is_provider_enabled",
            "created_at",
        ), "created_at"
    if resource == "services":
        rows = StaffService.objects.filter(tenant=tenant).exclude(
            tenant__category__slug=MEDICAL_CATEGORY
        )
        return rows.values(
            "id",
            "staff_profile_id",
            "service_id",
            "service__name",
            "service__name_fa",
            "price_tomans",
            "duration_minutes",
            "is_active",
            "created_at",
        ), "created_at"
    if resource == "scheduling":
        policy = get_object_or_404(
            SchedulingPolicy.objects.filter(staff_profile__membership__tenant=tenant), pk=staff_id
        )
        return {
            "staff_id": policy.pk,
            "mode": policy.mode,
            "rolling_days": policy.rolling_days,
            "fixed_start_date": policy.fixed_start_date,
            "fixed_end_date": policy.fixed_end_date,
            "notice_minutes": policy.minimum_notice_minutes,
            "slot_minutes": policy.slot_increment_minutes,
            "gap_minutes": policy.appointment_gap_minutes,
            "weekly": _interval_page(
                WeeklyInterval.objects.filter(policy=policy),
                ("weekday", "kind", "minutes"),
                "weekday",
                "minutes",
            ),
            "overrides": _interval_page(
                DateOverrideInterval.objects.filter(policy=policy),
                ("date", "kind", "minutes"),
                "date",
                "minutes",
            ),
            "blocks": _interval_page(
                TimeBlock.objects.filter(policy=policy), ("timespan",), "timespan"
            ),
        }
    raise Http404


def _interval_page(rows, fields, *ordering):
    results = list(rows.values(*fields).order_by(*ordering, "pk")[:26])
    for row in results:
        for name in ("minutes", "timespan"):
            if name in row:
                value = row[name]
                row[name] = {"start": value.lower, "end": value.upper}
    return {"results": results[:25], "has_more": len(results) > 25}


class Investigation(PrivateAPI):
    tenant_context = False

    @extend_schema(parameters=[PeriodInput], responses={200: InvestigationOutput})
    def get(self, request, ticket_id, resource=None):
        params = query_params(request, *PERIOD_QUERY, "purpose", "cursor", "record_id", "staff_id")
        purpose = purpose_from(params)
        report_budget(request, "support-investigation", (12, 60, 300))
        with transaction.atomic():
            actor, grant, session = require_session(request)
            ticket = support_ticket(grant, ticket_id, active=True)
            now = now_db()
            period = period_from(params, now)
            if self.tenant_context:
                tenant = context_tenant(request, ticket, actor, grant, session, purpose)
                bookings = Booking.objects.filter(tenant=tenant)
                intents = PaymentIntent.objects.filter(tenant=tenant)
                wallet = Wallet.objects.filter(tenant=tenant).first()
            else:
                tenant = None
                bookings = Booking.objects.filter(customer=ticket.submitted_by)
                intents = financial.customer_intents(ticket.submitted_by_id)
                wallet = Wallet.objects.filter(user=ticket.submitted_by).first()
            if resource is None:
                if tenant:
                    profile, owner = tenant_profile(tenant)
                else:
                    profile, owner = customer_profile(ticket.submitted_by), None
                current = (
                    balances(wallet, owner_id=owner.user_id if owner else None, evaluated_at=now)
                    if wallet
                    else None
                )
                return Response(
                    InvestigationOutput(
                        {
                            "period": period.as_dict(),
                            "evaluated_at": now,
                            "profile": profile,
                            "wallet": money_strings(current) if current else None,
                        }
                    ).data
                )
            if resource == "bookings":
                rows = investigation_bookings(selectors.within(bookings, "starts_at", period))
                timestamp = "starts_at"
            elif resource == "booking-events":
                rows = selectors.within(
                    BookingEvent.objects.filter(
                        booking__in=bookings, kind__in=(*selectors.CANCELLATIONS, "rescheduled")
                    ),
                    "recorded_at",
                    period,
                ).values("id", "booking_id", "kind", "recorded_at", "previous_start", "next_start")
                timestamp = "recorded_at"
            elif resource == "payments":
                rows = financial.payment_history(intents, period, investigation=True)
                timestamp = "created_at"
            elif resource == "reconciliation":
                rows = selectors.within(
                    ReconciliationCase.objects.filter(attempt__intent__in=intents),
                    "opened_at",
                    period,
                ).values("id", "attempt_id", "reason", "opened_at", "resolved_at")
                timestamp = "opened_at"
            elif resource in ("wallet", "compensation"):
                rows, timestamp = financial.wallet_history(
                    wallet, period, resource, investigation=True
                )
            elif resource == "tickets" and not tenant:
                rows = Ticket.objects.filter(submitted_by=ticket.submitted_by).values(
                    "id", "category", "status", "auto_close_at", "created_at"
                )
                timestamp = "created_at"
            elif tenant and resource in ("members", "services", "scheduling"):
                result = operational_resources(tenant, resource, uuid_filter(params, "staff_id"))
                if resource == "scheduling":
                    return Response(result)
                rows, timestamp = result
            else:
                raise Http404
            record = uuid_filter(params, "record_id")
            if record:
                rows = rows.filter(pk=record)
            scope = f"{ticket.pk}:{tenant.pk if tenant else ticket.submitted_by_id}:{purpose}:{period.start}:{period.end}"
            project = None
            if resource == "tickets":

                def project(row):
                    return {
                        "id": row["id"],
                        "category": row["category"],
                        "created_at": row["created_at"],
                        "status": effective_status(row["status"], row["auto_close_at"], now),
                    }

            return Response(page_data(request, rows, timestamp, bound_scope=scope, project=project))


class InvestigationHistory(Investigation):
    @extend_schema(parameters=[PeriodInput], responses={200: ReportHistoryOutput})
    def get(self, request, ticket_id, resource=None):
        return super().get(request, ticket_id, resource)


urlpatterns = [
    path(
        "support/tickets/<uuid:ticket_id>/investigation/customer/",
        Investigation.as_view(),
        name="support-customer",
    ),
    path(
        "support/tickets/<uuid:ticket_id>/investigation/customer/records/<slug:resource>/",
        InvestigationHistory.as_view(),
        name="support-customer-history",
    ),
    path(
        "support/tickets/<uuid:ticket_id>/investigation/tenant-candidates/",
        TenantCandidates.as_view(),
        name="support-tenant-candidates",
    ),
    path(
        "support/tickets/<uuid:ticket_id>/investigation/tenant-context/",
        TenantContext.as_view(),
        name="support-tenant-context",
    ),
    path(
        "support/tickets/<uuid:ticket_id>/investigation/tenant/",
        Investigation.as_view(tenant_context=True),
        name="support-tenant",
    ),
    path(
        "support/tickets/<uuid:ticket_id>/investigation/tenant/records/<slug:resource>/",
        InvestigationHistory.as_view(tenant_context=True),
        name="support-tenant-history",
    ),
]
