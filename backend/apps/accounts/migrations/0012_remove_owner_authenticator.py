from django.db import migrations

SQL = """
LOCK TABLE public.accounts_ownerauthenticator IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.accounts_ownerauthenticator) THEN
        RAISE EXCEPTION 'Owner authenticator records exist. Deletion requires explicit approval.';
    END IF;
END;
$$;
DROP TABLE public.accounts_ownerauthenticator RESTRICT;
DROP FUNCTION public.accounts_guard_owner_factor() RESTRICT;
"""


class Migration(migrations.Migration):
    dependencies = [("accounts", "0011_backoffice_history_integrity")]
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(SQL)],
            state_operations=[migrations.DeleteModel(name="OwnerAuthenticator")],
        ),
    ]
