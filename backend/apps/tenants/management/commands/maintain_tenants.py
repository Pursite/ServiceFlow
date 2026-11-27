from datetime import timedelta
from time import sleep

from django.core.management.base import BaseCommand
from django.utils import timezone

from ...delivery import advance_intent, expire_invitation
from ...invitations import LIVE
from ...media import clean_media
from ...models import (
    Invitation,
    InvitationDeliveryIntent,
    InvitationStatus,
    TenantCommandReceipt,
    TenantMediaObject,
)

BATCH_SIZE = 100


class Command(BaseCommand):
    help = "Expire tenant invitations, prepare eligible deliveries, and reclaim private media."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once", action="store_true", help="Process one bounded maintenance batch."
        )

    def handle(self, *args, **options):
        while True:
            now = timezone.now()
            for identifier, tenant_id in list(
                Invitation.objects.filter(
                    status=InvitationStatus.PENDING,
                    expires_at__lte=now,
                )
                .order_by("expires_at", "id")
                .values_list("id", "tenant_id")[:BATCH_SIZE]
            ):
                expire_invitation(identifier, tenant_id)
            for identifier in list(
                InvitationDeliveryIntent.objects.filter(
                    status__in=LIVE,
                    next_check_at__lte=now,
                )
                .order_by("next_check_at", "id")
                .values_list("id", flat=True)[:BATCH_SIZE]
            ):
                advance_intent(identifier)
            for identifier in list(
                TenantMediaObject.objects.filter(next_cleanup_at__lte=now)
                .order_by(
                    "next_cleanup_at",
                    "id",
                )
                .values_list("id", flat=True)[:BATCH_SIZE]
            ):
                clean_media(identifier)
            old = Invitation.objects.filter(
                resolved_at__lt=now - timedelta(days=30),
                destination_digest__isnull=False,
            )
            old.filter(pk__in=list(old.values_list("pk", flat=True)[:BATCH_SIZE])).update(
                destination_digest=None,
                destination_tail="",
            )
            expired = TenantCommandReceipt.objects.filter(expires_at__lte=now)
            expired.filter(pk__in=list(expired.values_list("pk", flat=True)[:BATCH_SIZE])).delete()
            if options["once"]:
                return
            sleep(30)
