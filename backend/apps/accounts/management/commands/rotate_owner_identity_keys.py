from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from apps.accounts.models import OwnerIdentity, User
from apps.accounts.services.errors import AccountError
from apps.accounts.services.owner_identity import decrypt_value, encrypt_value, key_for


class Command(BaseCommand):
    help = "Count stale identity envelopes or rotate an explicitly authorized bounded batch."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--expected-key-id")
        parser.add_argument("--limit", type=int, default=100)

    @sensitive_variables()
    def handle(self, **options):
        active = settings.OWNER_IDENTITY_ACTIVE_KEY_ID
        rows = OwnerIdentity.objects.exclude(key_id=active)
        if not options["apply"]:
            self.stdout.write(f"Envelopes requiring rotation: {rows.count()}")
            return
        if not active or active != options["expected_key_id"] or not 1 <= options["limit"] <= 1000:
            raise CommandError("Specify the current key identifier and a limit from 1 to 1000.")
        rotated = 0
        try:
            key_for(active)
            for user_id in list(
                rows.order_by("pk").values_list("pk", flat=True)[: options["limit"]]
            ):
                with transaction.atomic():
                    User.objects.select_for_update().filter(pk=user_id).first()
                    row = rows.select_for_update().filter(pk=user_id).first()
                    if row:
                        replacement = encrypt_value(user_id, decrypt_value(row))
                        OwnerIdentity.objects.filter(pk=user_id).update(**replacement)
                        rotated += 1
        except AccountError:
            raise CommandError(
                f"Rotation stopped after {rotated} envelopes. Check key availability."
            ) from None
        self.stdout.write(f"Envelopes rotated: {rotated}")
