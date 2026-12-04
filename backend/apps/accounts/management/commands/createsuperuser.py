from django.contrib.auth.management.commands.createsuperuser import Command as DjangoCommand

from apps.accounts.managers import superuser_id_receiver


class Command(DjangoCommand):
    def handle(self, *args, **options):
        created_id = None

        def remember_id(user_id):
            nonlocal created_id
            created_id = user_id

        # Django keeps the prompts and validation but discards the manager's result.
        token = superuser_id_receiver.set(remember_id)
        try:
            result = super().handle(*args, **options)
        finally:
            superuser_id_receiver.reset(token)

        if created_id is not None and options["verbosity"] >= 1:
            self.stdout.write(
                f"User ID: {created_id}\n\n"
                "To configure this account as the ServiceFlow site owner,\n"
                "add the following line to your environment configuration:\n\n"
                f"SITE_OWNER_USER_ID={created_id}"
            )
        return result
