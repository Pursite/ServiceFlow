from django.core.management.base import BaseCommand, CommandError

from apps.tickets.media import maintain


class Command(BaseCommand):
    help = "Reclaim detached Ticket uploads and report retryable work."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 100:
            raise CommandError("Limit must be between 1 and 100.")
        removed, deferred, overdue = maintain(limit)
        self.stdout.write(
            f"removed={removed} deferred={deferred} due_work_remaining={str(overdue).lower()}"
        )
