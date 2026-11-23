from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from ...models import User
from ...services.challenges import lock_emails
from ...services.registration import eligible, release_reservation


class Command(BaseCommand):
    help = "Release expired public email reservations in small locked transactions."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, limit, **options):
        if not 1 <= limit <= 1000:
            raise CommandError("Use a batch limit between 1 and 1000.")
        candidates = list(
            User.objects.filter(
                is_active=True,
                is_staff=False,
                retired_at__isnull=True,
                email_confirmation_expires_at__lte=timezone.now(),
                email_verified_at__isnull=True,
            )
            .order_by("email_confirmation_expires_at", "pk")
            .values_list("pk", "email")[:limit]
        )
        released = 0
        for user_id, email in candidates:
            with transaction.atomic(durable=True):
                lock_emails(email)
                user = User.objects.select_for_update().filter(pk=user_id, email=email).first()
                if (
                    eligible(user)
                    and not user.has_verified_email
                    and user.email_confirmation_expires_at
                    and user.email_confirmation_expires_at <= timezone.now()
                ):
                    release_reservation(user)
                    released += 1
        self.stdout.write(f"Released {released} expired email reservations.")
