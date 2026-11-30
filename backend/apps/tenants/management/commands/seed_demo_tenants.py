from django.core.management.base import BaseCommand

from ...demo_tenants import execute


class Command(BaseCommand):
    help = "Validate, provision, or clean the guarded ServiceFlow development demo."

    def add_arguments(self, parser):
        operation = parser.add_mutually_exclusive_group()
        operation.add_argument("--dry-run", action="store_true")
        operation.add_argument("--apply", action="store_true")
        parser.add_argument("--cleanup", action="store_true")
        parser.add_argument("--reviewer-id", type=int)
        parser.add_argument("--expect-host", required=True)
        parser.add_argument("--expect-port", type=int, required=True)
        parser.add_argument("--expect-database", required=True)
        parser.add_argument("--expect-role", required=True)

    def handle(self, *args, **options):
        self.stdout.write(execute(options))
