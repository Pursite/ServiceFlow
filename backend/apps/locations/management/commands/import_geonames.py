import json
from pathlib import Path
from zipfile import BadZipFile

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection

from ...geonames_import import import_snapshot
from ...geonames_source import SourceError, read_manifest


class Command(BaseCommand):
    help = "Validate and optionally publish a local, hash-pinned GeoNames snapshot."

    def add_arguments(self, parser):
        parser.add_argument("--source-dir", type=Path, required=True)
        parser.add_argument("--manifest", type=Path, required=True)
        parser.add_argument("--expect-database")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            snapshot, files = read_manifest(options["manifest"])
            if options["apply"]:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT current_database()")
                    actual_name = cursor.fetchone()[0]
                if not options["expect_database"] or options["expect_database"] != actual_name:
                    raise SourceError(
                        "Publication requires --expect-database matching the actual database."
                    )
            report = import_snapshot(
                options["source_dir"], snapshot, files, dry_run=options["dry_run"]
            )
        except (SourceError, OSError, BadZipFile) as error:
            raise CommandError(f"GeoNames import refused: {error}") from None
        except DatabaseError as error:
            sqlstate = getattr(error.__cause__, "sqlstate", None) or "unknown"
            raise CommandError(f"GeoNames database operation failed ({sqlstate}).") from None
        self.stdout.write(json.dumps(report, ensure_ascii=False, sort_keys=True))
        if report["conflicts"]:
            raise CommandError("Some countries require identity reconciliation before publication.")
