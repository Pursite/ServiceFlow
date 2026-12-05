import getpass
import sys

import pyotp
from django.contrib.auth.hashers import check_password
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.views.decorators.debug import sensitive_variables

from apps.accounts import owner_auth
from apps.accounts.services.errors import AccountError


class Command(BaseCommand):
    help = "Enroll, replace, or re-encrypt the configured owner's Backoffice authenticator."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("enroll", "replace", "rotate-key"))

    @sensitive_variables()
    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("A private interactive terminal is required.")
        try:
            owner = owner_auth.current_owner()
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(), current_user, inet_server_port()")
                database, role, port = cursor.fetchone()
            host = connection.settings_dict["HOST"] or "local socket"
            self.stdout.write(
                f"Target {database} on {host} (port {port}) as {role}. Owner ID {owner.pk}."
            )
            if (
                input("Type the database name and owner ID to confirm: ")
                != f"{database} {owner.pk}"
            ):
                raise CommandError("Target confirmation failed.")
            if options["action"] == "rotate-key":
                owner_auth.rotate_key()
                self.stdout.write("Authenticator key updated.")
                return
            password = getpass.getpass("Owner password: ")
            if not check_password(password, owner.password):
                raise CommandError("Owner authentication failed.")
            seed = pyotp.random_base32()
            self.stdout.write("Add this seed to your authenticator on this private terminal only.")
            self.stdout.write(seed)
            code = getpass.getpass("New authenticator code: ")
            owner_auth.enroll(
                owner.pk, password, seed, code, replace=options["action"] == "replace"
            )
            self.stdout.write("Authenticator confirmed. Wait for the next code before signing in.")
        except AccountError, PermissionDenied, EOFError:
            raise CommandError("Authenticator operation rejected.") from None
