from time import monotonic

from django.core.management.base import BaseCommand, CommandError

from apps.tickets.media import clean_one
from apps.tickets.models import Status, Ticket, TicketAttachment
from apps.tickets.policy import now_db
from apps.tickets.services import close_next


class Command(BaseCommand):
    help = "Close overdue tickets and reclaim detached private uploads."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 100:
            raise CommandError("Limit must be between 1 and 100.")
        deadline = monotonic() + 10
        closed = removed = deferred = work = 0
        while work < limit and monotonic() < deadline:
            changed = close_next()
            closed += int(changed)
            work += int(changed)
            if work == limit or monotonic() >= deadline:
                break
            reclaimed = clean_one()
            if reclaimed is None and not changed:
                break
            if reclaimed is not None:
                work += 1
                removed += int(reclaimed)
                deferred += int(not reclaimed)
        now = now_db()
        overdue = Ticket.objects.filter(status=Status.IN_REVIEW, auto_close_at__lte=now).exists()
        media_due = TicketAttachment.objects.filter(
            ticket__isnull=True, reclaim_at__lte=now
        ).exists()
        self.stdout.write(
            f"closed={closed} removed={removed} deferred={deferred} "
            f"due_work_remaining={str(overdue or media_due).lower()}"
        )
