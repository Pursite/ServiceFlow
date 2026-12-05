from time import monotonic

from django.core.management.base import BaseCommand, CommandError

from apps.tickets.assignment import assignment_backlog, try_assignment
from apps.tickets.media import clean_one
from apps.tickets.models import Status, Ticket, TicketAttachment
from apps.tickets.policy import now_db
from apps.tickets.services import close_next


class Command(BaseCommand):
    help = "Close overdue tickets and reclaim detached private uploads, and recover ticket assignments."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 100:
            raise CommandError("Limit must be between 1 and 100.")
        deadline = monotonic() + 10
        closed = removed = deferred = assigned = work = 0
        while work < limit and monotonic() < deadline:
            before = work
            for operation in (close_next, clean_one, try_assignment):
                if work >= limit or monotonic() >= deadline:
                    break
                result = operation()
                if operation is clean_one and result is not None:
                    removed += int(result)
                    deferred += int(not result)
                    work += 1
                elif result:
                    closed += int(operation is close_next)
                    assigned += int(operation is try_assignment)
                    work += 1
            if work == before:
                break
        now = now_db()
        overdue = Ticket.objects.filter(status=Status.IN_REVIEW, auto_close_at__lte=now).exists()
        media_due = TicketAttachment.objects.filter(
            ticket__isnull=True, reclaim_at__lte=now
        ).exists()
        backlog = assignment_backlog(now)
        assignment_due = bool(backlog["actionable_assignments"])
        fields = " ".join(f"{key}={str(value).lower()}" for key, value in backlog.items())
        self.stdout.write(
            f"closed={closed} removed={removed} deferred={deferred} assignment_changes={assigned} "
            f"{fields} closure_due={str(overdue).lower()} media_due={str(media_due).lower()} "
            f"due_work_remaining={str(overdue or media_due or assignment_due).lower()}"
        )
