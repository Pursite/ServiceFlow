import json

from django.core.management.base import BaseCommand, CommandError

from apps.payments.configuration import config
from apps.payments.worker import maintain


class Command(BaseCommand):
    help = "Process due Payment work with bounded batches and no live action by default."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 100:
            raise CommandError("Limit must be between 1 and 100.")
        if not config().verifier:
            raise CommandError(
                "Payments maintenance requires its separately configured verifier process."
            )
        self.stdout.write(json.dumps(maintain(limit), sort_keys=True))
