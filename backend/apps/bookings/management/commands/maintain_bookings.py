import json
from time import monotonic

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from django.db.models import Count

from apps.bookings import delivery, maintenance, services
from apps.notifications.contracts import BOOKING_TEMPLATE
from apps.notifications.models import NotificationDelivery, State


def _oldest_age(now, rows, timestamp):
    oldest = rows.order_by(timestamp).values_list(timestamp, flat=True).first()
    return int((now - oldest).total_seconds()) if oldest else 0


class Command(BaseCommand):
    help = "Expire due bookings and requests and relay Booking notices."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("Limit must be between 1 and 500.")
        started = monotonic()
        try:
            holds, requests = maintenance.expire_due(limit=limit)
            notices = delivery.relay_due(limit=limit)
            now = services.now_db()
            overdue = max(
                _oldest_age(now, maintenance.due_holds(now), "hold_expires_at"),
                _oldest_age(now, maintenance.due_requests(now), "deadline"),
                _oldest_age(now, delivery.due_notices(now), "next_attempt_at"),
            )
            outcomes = dict(
                NotificationDelivery.objects.filter(
                    template=BOOKING_TEMPLATE,
                    state__in=(State.UNKNOWN, State.FAILED),
                )
                .order_by()
                .values_list("state")
                .annotate(count=Count("pk"))
            )
        except DatabaseError:
            raise CommandError(
                "Booking maintenance could not complete its database work."
            ) from None
        self.stdout.write(
            json.dumps(
                {
                    "event": "booking_maintenance",
                    "holds": holds,
                    "requests": requests,
                    "notices": notices,
                    "retained_delivery_outcomes": outcomes,
                    "oldest_due_seconds": overdue,
                    "elapsed_ms": round((monotonic() - started) * 1000),
                },
                sort_keys=True,
            )
        )
        if any(
            result["failed"] or result["retryable_failure"] for result in (holds, requests, notices)
        ):
            raise CommandError("Booking maintenance left work for the next run.")
