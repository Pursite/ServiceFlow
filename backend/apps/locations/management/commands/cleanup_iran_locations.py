import json

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction

from apps.locations.iran_cleanup import MODELS, advance, review, start
from apps.locations.iran_import import COUNTS


class Command(BaseCommand):
    help = "Review a geographic cleanup plan, then apply or resume it in bounded batches."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=5000)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--approve-fingerprint")
        parser.add_argument("--backup-reference")
        parser.add_argument("--max-batches", type=int)

    def handle(
        self, *, batch_size, apply, approve_fingerprint, backup_reference, max_batches, **options
    ):
        if not 1 <= batch_size <= 10000 or max_batches is not None and max_batches < 1:
            raise CommandError("Choose a batch size of 1 to 10000 and a positive batch limit.")
        try:
            if not apply:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    self.stdout.write(
                        json.dumps(review(cursor, batch_size, expected=COUNTS), indent=2)
                    )
                return
            if (
                not settings.IRAN_CATALOG_PUBLICATION_ENABLED
                or not approve_fingerprint
                or not backup_reference
            ):
                raise CommandError(
                    "The operation gate, approved fingerprint, and reviewed backup reference are required."
                )
            if len(backup_reference) > 512:
                raise CommandError("The backup reference is too long.")
            run = start(approve_fingerprint, backup_reference, batch_size, expected=COUNTS)
            processed = 0
            while run.phase < len(MODELS) and (max_batches is None or processed < max_batches):
                run = advance(run.pk)
                processed += 1
                self.stdout.write(
                    json.dumps(
                        {
                            "fingerprint": run.pk,
                            "phase": run.phase,
                            "checkpoint": run.checkpoint,
                            "deleted": run.deleted,
                            "complete": run.phase == len(MODELS),
                        }
                    )
                )
                self.stdout.flush()
        except (ValueError, ObjectDoesNotExist, DatabaseError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            raise CommandError(
                f"Cleanup stopped. Committed checkpoints are preserved. {detail}"
            ) from None
