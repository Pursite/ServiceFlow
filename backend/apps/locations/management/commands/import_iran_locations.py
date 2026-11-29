import json

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError

from apps.locations.iran_import import ADVISORY_LOCK, load, preflight, prune, publish, read_file

DEPENDENT_TABLES = {
    "locations_region",
    "locations_city",
    "locations_userlocationpreference",
    "tenants_businesslocation",
}


class Command(BaseCommand):
    help = "Review or apply a pinned Iranian geographic catalog operation."

    def add_arguments(self, parser):
        parser.add_argument("--source-dir", required=True)
        parser.add_argument(
            "--crosswalk", action="store_true", help="Read crosswalk.json from source-dir."
        )
        parser.add_argument("--operation", choices=("publish", "prune"), default="publish")
        parser.add_argument("--batch-size", type=int, default=5000)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--approve-fingerprint")
        parser.add_argument("--backup-reference")

    def handle(self, **options):
        if not 1 <= options["batch_size"] <= 10000:
            raise CommandError("Batch size must be between 1 and 10000.")
        try:
            dataset = load(options["source_dir"])
            crosswalk = (
                read_file(options["source_dir"], "crosswalk.json")[0]
                if options["crosswalk"]
                else {}
            )
            if not isinstance(crosswalk, dict) or any(
                key not in ("provinces", "cities") or not isinstance(rows, dict)
                for key, rows in crosswalk.items()
            ):
                raise ValueError("Invalid crosswalk structure")
            report = self.run_operation(dataset, crosswalk, options)
        except (
            ValueError,
            ObjectDoesNotExist,
            ProtectedError,
            IntegrityError,
            OSError,
            TypeError,
        ) as exc:
            raise CommandError(
                f"Geographic operation aborted ({type(exc).__name__}). Check input and references."
            ) from None
        self.stdout.write(json.dumps(report, indent=2, default=str))

    def run_operation(self, dataset, crosswalk, options):
        with transaction.atomic(), connection.cursor() as cursor:
            if options["apply"]:
                if not settings.IRAN_CATALOG_PUBLICATION_ENABLED or not options["backup_reference"]:
                    raise CommandError(
                        "Publication authorization and a reviewed backup reference are required."
                    )
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK,))
            else:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            report = preflight(
                cursor,
                dataset,
                crosswalk,
                operation=options["operation"],
                batch_size=options["batch_size"],
            )
            if not options["apply"]:
                return report
            if report["approval_fingerprint"] != options["approve_fingerprint"]:
                raise CommandError(
                    "The database or inputs changed. Review a fresh preflight report."
                )
            if set(row[0] for row in report["dependencies"]) - DEPENDENT_TABLES:
                raise CommandError("Additional geographic foreign keys require explicit review.")
            if options["operation"] == "publish":
                report["published"] = publish(dataset, crosswalk)
            else:
                if not report["current_release"]:
                    raise CommandError("Publish and verify the replacement catalog before pruning.")
                report.update(prune(options["batch_size"]))
            return report
