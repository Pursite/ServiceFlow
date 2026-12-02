import json
from collections import Counter
from time import monotonic

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.notifications.services import NotificationDedupeConflict
from apps.tenants.services import TenantError
from apps.wallets import delivery, services
from apps.wallets.models import DepositReservation, ReservationState
from apps.wallets.policy import now_db


class Command(BaseCommand):
    help = "Release matured deposits and relay eligible Wallets notices."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("Limit must be between 1 and 500.")
        now = now_db()
        expires = monotonic() + 35
        releases = DepositReservation.objects.filter(
            state=ReservationState.RESERVED, release_at__lte=now
        ).order_by("release_at", "booking_id")
        work = (
            (delivery.overdue_to_notify(now), delivery.queue_overdue),
            (delivery.due_notices(now), delivery.relay),
            (releases, services.release_deposit),
        )
        results = Counter()
        for rows, operation in work:
            for identifier in list(rows.values_list("pk", flat=True)[:limit]):
                if monotonic() >= expires:
                    results["run_budget_exhausted"] += 1
                    self.stdout.write(json.dumps(results, sort_keys=True))
                    return
                try:
                    outcome = operation(identifier)
                except TenantError as error:
                    outcome = error.code
                except NotificationDedupeConflict:
                    outcome = "notice_dedupe_conflict"
                except DatabaseError as error:
                    if getattr(error.__cause__, "sqlstate", "") not in {
                        "40P01",
                        "40001",
                        "55P03",
                        "57014",
                    }:
                        raise CommandError(
                            "Wallet maintenance encountered a database integrity error."
                        ) from None
                    outcome = "retryable_failure"
                results[outcome if isinstance(outcome, str) else "released"] += 1
        self.stdout.write(json.dumps(results, sort_keys=True))
