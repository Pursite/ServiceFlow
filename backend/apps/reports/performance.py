"""Support performance is derived from authored replies and actual closure events."""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Exists, F, Max, Min, OuterRef, Q, Subquery
from django.http import Http404
from django.urls import path
from django.utils import translation
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.support import now_db, require_session
from apps.common.private_api import PrivateAPI
from apps.tenants.api import query_params
from apps.tickets.api import ticket_state
from apps.tickets.conversation_api import OwnerPermission
from apps.tickets.models import AuthorRole, Category, Status, Ticket, TicketEvent, TicketMessage
from apps.tickets.selectors import closure_details, due_closure, effective_status, status_filter

from .api import PERIOD_QUERY, page_data, report_budget, uuid_filter
from .filters import PeriodInput, period_from
from .selectors import within


def replies():
    return TicketMessage.objects.filter(author_role=AuthorRole.SUPPORT)


def first_replies():
    earlier = (
        replies()
        .filter(ticket_id=OuterRef("ticket_id"))
        .filter(
            Q(created_at__lt=OuterRef("created_at"))
            | Q(created_at=OuterRef("created_at"), pk__lt=OuterRef("pk"))
        )
    )
    return replies().filter(~Exists(earlier))


def manual_closures():
    return TicketEvent.objects.filter(status=Status.CLOSED, origin="HUMAN")


def member_summary(member_ids, period, rows):
    messages = within(
        replies().filter(author_id__in=member_ids, ticket__in=rows), "created_at", period
    )
    first = within(
        first_replies().filter(author_id__in=member_ids, ticket__in=rows), "created_at", period
    )
    closed = within(
        manual_closures().filter(actor_id__in=member_ids, ticket__in=rows), "occurred_at", period
    )
    reply_totals = {
        item["author_id"]: item
        for item in messages.values("author_id").annotate(
            replies=Count("pk"),
            answered_tickets=Count("ticket_id", distinct=True),
        )
    }
    durations = first.values("author_id").annotate(
        first_responses=Count("pk"),
        fastest=Min(F("created_at") - F("ticket__created_at")),
        slowest=Max(F("created_at") - F("ticket__created_at")),
    )
    first_totals = {item["author_id"]: item for item in durations}
    close_totals = dict(
        closed.values("actor_id").annotate(count=Count("pk")).values_list("actor_id", "count")
    )
    return {
        member: {
            "support_member_id": member,
            "replies": reply_totals.get(member, {}).get("replies", 0),
            "answered_tickets": reply_totals.get(member, {}).get("answered_tickets", 0),
            "first_responses": first_totals.get(member, {}).get("first_responses", 0),
            "fastest_first_response_seconds": _seconds(first_totals.get(member, {}).get("fastest")),
            "slowest_first_response_seconds": _seconds(first_totals.get(member, {}).get("slowest")),
            "manual_closures": close_totals.get(member, 0),
        }
        for member in member_ids
    }


def _seconds(duration):
    return duration.days * 86_400 + duration.seconds if duration is not None else None


def with_closure_event(rows):
    closed = TicketEvent.objects.filter(
        ticket_id=OuterRef("pk"), revision=OuterRef("revision"), status=Status.CLOSED
    )
    return rows.annotate(
        closed_origin=Subquery(closed.values("origin")[:1]),
        closed_recorded=Subquery(closed.values("occurred_at")[:1]),
    )


def project_history_row(row, now):
    status = effective_status(row["status"], row["auto_close_at"], now)
    closure = closure_details(
        status, row["auto_close_at"], row["closed_origin"], row["closed_recorded"]
    )
    return {
        "id": row["id"],
        "category": row["category"],
        "display_title": str(Category(row["category"]).label),
        "status": status,
        "created_at": row["created_at"],
        "auto_close_at": row["auto_close_at"],
        "last_support_reply_at": row["last_support_reply_at"],
        **closure,
    }


def relevant_tickets(rows, member_id, period, date_basis, now):
    answers = replies().filter(ticket_id=OuterRef("pk"))
    manual = manual_closures().filter(ticket_id=OuterRef("pk"))
    if member_id is not None:
        answers = answers.filter(author_id=member_id)
        manual = manual.filter(actor_id=member_id)
    rows = rows.filter(Exists(answers) | Exists(manual))
    if date_basis == "opened":
        return within(rows, "created_at", period)
    if date_basis == "reply":
        return rows.filter(Exists(within(answers, "created_at", period)))
    if date_basis == "first_response":
        first = first_replies().filter(ticket_id=OuterRef("pk"))
        if member_id is not None:
            first = first.filter(author_id=member_id)
        return rows.filter(Exists(within(first, "created_at", period)))
    # An automatic closure belongs to a conversation, never to a support actor.
    rows = with_closure_event(rows)
    start, end = period.bounds
    return rows.filter(
        Q(closed_origin="HUMAN", closed_recorded__gte=start, closed_recorded__lt=end)
        | (
            Q(auto_close_at__gte=start, auto_close_at__lt=end)
            & (Q(closed_origin="SYSTEM") | due_closure(now))
        )
    )


def project_case(ticket, now, member_id=None):
    result = ticket_state(ticket, now)
    actor_id = None
    if result["closure_reason"] == "MANUAL":
        actor_id = (
            ticket.events.filter(status=Status.CLOSED).values_list("actor_id", flat=True).first()
        )
    with translation.override(translation.get_language()):
        title = str(Category(ticket.category).label)
    return result | {
        "id": ticket.id,
        "category": ticket.category,
        "display_title": title,
        "description": ticket.description,
        "opened_at": ticket.created_at,
        "first_support_reply_at": ticket.first_support_reply_at,
        "closing_actor_id": actor_id if member_id is None or member_id == actor_id else None,
    }


class PerformanceOutput(serializers.Serializer):
    period = serializers.JSONField()
    evaluated_at = serializers.DateTimeField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = serializers.ListField(child=serializers.DictField())


class Performance(PrivateAPI):
    owner = False
    kind = "summary"
    workspace = False

    @extend_schema(parameters=[PeriodInput], responses={200: PerformanceOutput})
    def get(self, request, ticket_id=None):
        params = query_params(
            request,
            *PERIOD_QUERY,
            "cursor",
            "support_member_id",
            "category",
            "status",
            "ticket_id",
            "date_basis",
        )
        report_budget(request, "support-performance", (20, 100, 600))
        with transaction.atomic():
            if not self.owner:
                actor, _, _ = require_session(request)
                if "support_member_id" in params:
                    raise serializers.ValidationError(
                        {"support_member_id": ["Filter unavailable."]}
                    )
                member_id = actor.pk
            else:
                raw = params.get("support_member_id")
                if raw is not None and (
                    not raw.isascii()
                    or not raw.isdecimal()
                    or len(raw) > 19
                    or not 1 <= int(raw) < 2**63
                ):
                    raise serializers.ValidationError(
                        {"support_member_id": ["Invalid account identifier."]}
                    )
                member_id = int(raw) if raw is not None else None
            now = now_db()
            period = period_from(params, now)
            rows = Ticket.objects.all()
            if "status" in params:
                if params["status"] not in Status.values:
                    raise serializers.ValidationError({"status": ["Invalid status."]})
                rows = status_filter(rows, params["status"], now)
            if "category" in params:
                if params["category"] not in Category.values:
                    raise serializers.ValidationError({"category": ["Invalid category."]})
                rows = rows.filter(category=params["category"])
            identifier = uuid_filter(params, "ticket_id")
            if identifier:
                rows = rows.filter(pk=identifier)
            key = f"{self.kind}:{member_id}:{period.start}:{period.end}"
            if self.kind == "summary":
                queryset = (
                    get_user_model()
                    .objects.filter(
                        Q(platformsupportgrant__isnull=False)
                        | Q(pk__in=replies().values("author_id"))
                        | Q(pk__in=manual_closures().values("actor_id"))
                    )
                    .values("id", "first_name", "last_name")
                    .annotate(user_id=F("pk"))
                )
                if member_id is not None:
                    queryset = queryset.filter(pk=member_id)
                result = page_data(request, queryset, "user_id", bound_scope=key)
                metrics = member_summary([r["id"] for r in result["results"]], period, rows)
                result["results"] = [r | metrics[r["id"]] for r in result["results"]]
                if self.workspace:
                    from apps.tickets.assignment import eligible_grants, workload

                    counts = dict(
                        workload(
                            eligible_grants().filter(
                                pk__in=[item["id"] for item in result["results"]]
                            ),
                            now,
                        ).values_list("pk", "active_workload")
                    )
                    for row in result["results"]:
                        row["active_workload"] = counts.get(row["id"], 0)
            else:
                basis = params.get("date_basis", "reply")
                if basis not in ("reply", "opened", "first_response", "closed"):
                    raise serializers.ValidationError({"date_basis": ["Invalid date basis."]})
                visible = relevant_tickets(rows, member_id, period, basis, now)
                first = replies().filter(ticket_id=OuterRef("pk")).order_by("created_at", "id")
                visible = visible.annotate(
                    first_support_reply_at=Subquery(first.values("created_at")[:1])
                )
                if self.kind == "history":
                    base = with_closure_event(visible).values(
                        "id",
                        "category",
                        "status",
                        "created_at",
                        "auto_close_at",
                        "last_support_reply_at",
                        "closed_origin",
                        "closed_recorded",
                    )
                    result = page_data(
                        request,
                        base,
                        "created_at",
                        bound_scope=key,
                        project=lambda item: project_history_row(item, now),
                    )
                else:
                    ticket = visible.filter(pk=ticket_id).first()
                    if ticket is None:
                        raise Http404
                    messages = ticket.messages.all()
                    if member_id is not None and not self.owner:
                        messages = messages.filter(
                            Q(author_id=member_id) | Q(author_role=AuthorRole.CUSTOMER)
                        )
                    result = page_data(
                        request,
                        messages.values(
                            "id",
                            "author_role",
                            "body",
                            "author_id",
                            "created_at",
                        ),
                        "created_at",
                        bound_scope=key,
                    )
                    result["ticket"] = project_case(ticket, now, None if self.owner else member_id)
            return Response({"period": period.as_dict(), "evaluated_at": now, **result})


class OwnerPerformance(Performance):
    owner = True
    permission_classes = (OwnerPermission,)


urlpatterns = [
    path(
        "owner/support/performance/", OwnerPerformance.as_view(), name="owner-support-performance"
    ),
    path(
        "owner/support/history/",
        OwnerPerformance.as_view(kind="history"),
        name="owner-support-history",
    ),
    path(
        "owner/support/history/<uuid:ticket_id>/conversation/",
        OwnerPerformance.as_view(kind="detail"),
        name="owner-support-case",
    ),
    path("support/performance/me/", Performance.as_view(), name="support-performance"),
    path(
        "support/performance/me/history/",
        Performance.as_view(kind="history"),
        name="support-history",
    ),
    path(
        "support/performance/me/history/<uuid:ticket_id>/conversation/",
        Performance.as_view(kind="detail"),
        name="support-case",
    ),
]
