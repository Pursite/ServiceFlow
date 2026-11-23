from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import SecurityAdmission


class Command(BaseCommand):
    help = "Prune expired rate admission records in bounded batches."

    def handle(self, *args, **options):
        expiry = timezone.now()
        expired = SecurityAdmission.objects.filter(expires_at__lte=expiry)
        count = 0
        while batch := list(expired.order_by("expires_at").values_list("pk", flat=True)[:1000]):
            deleted, _ = expired.filter(pk__in=batch).delete()
            count += deleted
        self.stdout.write(f"Pruned {count} expired security admissions.")
