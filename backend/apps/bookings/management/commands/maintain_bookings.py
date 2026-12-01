from django.core.management.base import BaseCommand, CommandError

from apps.bookings import delivery, maintenance


class Command(BaseCommand):
    help = "Expire due bookings and requests and relay Booking notices."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("Limit must be between 1 and 500.")
        maintenance.expire_due(limit=limit)
        delivery.relay_due(limit=limit)
