"""Owner dashboard and support workload projections."""

from datetime import datetime, time, timedelta

from django.db.models import Count, Q, Sum

from apps.accounts.models import User
from apps.accounts.services.authentication import public_users
from apps.bookings.models import Booking, BookingEvent, State
from apps.payments.models import PaymentAttempt, PaymentIntent
from apps.tenants.models import Tenant
from apps.tenants.publication import publishable_tenants
from apps.tickets.assignment import eligible_grants, valid_assignments
from apps.tickets.models import AuthorRole, Status, Ticket
from apps.tickets.notices import unread_rows
from apps.tickets.selectors import active_tickets, status_filter, support_tickets
from apps.wallets.models import CompensationObligation

from .filters import TEHRAN
from .financial import payment_summary
from .selectors import CANCELLATIONS, appointment_rows, trend, within


def dashboard(period, now):
    tickets = active_tickets(valid_assignments(Ticket.objects.all()), now)
    open_obligations = CompensationObligation.objects.filter(settled_at__isnull=True)
    total = open_obligations.aggregate(amount=Sum("amount_tomans", default=0))["amount"]
    events = within(BookingEvent.objects.all(), "recorded_at", period)
    return {
        "period": period.as_dict(),
        "evaluated_at": now,
        "accounts": {
            "total": User.objects.count(),
            "public_eligible": public_users().count(),
            "inactive": User.objects.filter(is_active=False).count(),
            "retired": User.objects.filter(retired_at__isnull=False).count(),
        },
        "tenants": {
            "total": Tenant.objects.count(),
            "publishable": publishable_tenants().count(),
            "by_status": dict(
                Tenant.objects.order_by()
                .values("status")
                .annotate(total=Count("pk"))
                .values_list("status", "total")
            ),
        },
        "bookings": {
            "confirmed": events.filter(
                next_state=State.CONFIRMED, previous_state=State.HELD
            ).count(),
            "cancellations": events.filter(kind__in=CANCELLATIONS).count(),
            "upcoming": Booking.objects.filter(state=State.CONFIRMED, starts_at__gt=now).count(),
        },
        "booking_series": trend(
            appointment_rows(Booking.objects.all(), period).exclude(state=State.CANCELLED), period
        ),
        "tickets": tickets.aggregate(
            active=Count("pk"),
            unanswered=Count("pk", filter=Q(last_support_reply_at__isnull=True)),
            unassigned=Count("pk", filter=Q(valid_assignment=False)),
        ),
        "support": {"eligible": eligible_grants().count()},
        "payments": {
            "attempts_by_state": dict(
                PaymentAttempt.objects.filter(synthetic=False)
                .order_by()
                .values("state")
                .annotate(total=Count("pk"))
                .values_list("state", "total")
            ),
            **payment_summary(PaymentIntent.objects.all(), period),
        },
        "compensation": {
            "unsettled": open_obligations.count(),
            "unsettled_tomans": str(total),
            "restricted_tenants": open_obligations.filter(due_at__lte=now)
            .values("tenant_id")
            .distinct()
            .count(),
        },
    }


def support_workspace(actor, grant, now):
    from django.db.models import F

    assigned = support_tickets(grant)
    active = active_tickets(assigned, now)
    close_start = datetime.combine(
        now.astimezone(TEHRAN).date() - timedelta(days=6), time.min, tzinfo=TEHRAN
    )
    closed = (
        status_filter(assigned, Status.CLOSED, now)
        .filter(
            Q(
                status=Status.CLOSED,
                events__status=Status.CLOSED,
                events__origin="HUMAN",
                events__occurred_at__gte=close_start,
            )
            | (
                Q(auto_close_at__gte=close_start)
                & (
                    ~Q(status=Status.CLOSED)
                    | Q(events__status=Status.CLOSED, events__origin="SYSTEM")
                )
            )
        )
        .distinct()
    )
    return {
        "evaluated_at": now,
        **active.aggregate(
            assigned_active=Count("pk"),
            unanswered=Count("pk", filter=Q(last_support_reply_at__isnull=True)),
            needs_follow_up=Count("pk", filter=Q(last_message_at__gt=F("last_support_reply_at"))),
            approaching_deadline=Count(
                "pk", filter=Q(auto_close_at__lte=now + timedelta(minutes=30))
            ),
        ),
        "recently_closed": closed.count(),
        "unread_count": unread_rows(assigned, actor, AuthorRole.SUPPORT, now)
        .filter(unread=True)
        .count(),
    }
