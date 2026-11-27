from django.core.management.base import BaseCommand, CommandError

from ...seed_data import DATASET, SECTIONS, InvalidDataset, read_dataset
from ...services import SeedConflict, initialize_catalog


class Command(BaseCommand):
    help = "Insert bundled catalog records without overwriting existing reference data."

    def add_arguments(self, parser):
        parser.add_argument(
            "--validate-only", action="store_true", help="Validate without database access."
        )

    def handle(self, *args, **options):
        try:
            dataset = read_dataset(DATASET)
        except InvalidDataset as error:
            raise CommandError(str(error)) from None

        if options["validate_only"]:
            for model, (name, relationships) in SECTIONS.items():
                entries = dataset[model]
                self.stdout.write(f"{name}: {len(entries)} records")
                for field in relationships:
                    count = sum(len(entry.links[field]) for entry in entries.values())
                    self.stdout.write(f"{name}.{field}: {count} links")
            return

        try:
            result = initialize_catalog(dataset)
        except SeedConflict as error:
            for conflict in error.conflicts:
                self.stderr.write(conflict)
            raise CommandError(str(error)) from None

        for model, (name, relationships) in SECTIONS.items():
            self.stdout.write(
                f"{name}: {result.created[model]} created, {result.unchanged[model]} unchanged"
            )
            for field in relationships:
                key = f"{name}.{field}"
                self.stdout.write(f"{key}: {result.links_created.get(key, 0)} links created")
        self.stdout.write("0 catalog conflicts.")
