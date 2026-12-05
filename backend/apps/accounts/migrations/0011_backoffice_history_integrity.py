from django.db import migrations

SQL = """
CREATE FUNCTION public.accounts_guard_owner_factor() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.owner_id <> OLD.owner_id
       OR NEW.generation NOT IN (OLD.generation, OLD.generation + 1)
       OR (NEW.generation = OLD.generation AND NEW.last_step < OLD.last_step)
       OR (NEW.generation = OLD.generation AND NEW.enrolled_at <> OLD.enrolled_at) THEN
        RAISE EXCEPTION 'Invalid owner factor revision.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounts_owner_factor_revision BEFORE UPDATE ON public.accounts_ownerauthenticator
FOR EACH ROW EXECUTE FUNCTION public.accounts_guard_owner_factor();
CREATE TRIGGER accounts_owner_factor_delete BEFORE DELETE ON public.accounts_ownerauthenticator
FOR EACH ROW EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE TRIGGER accounts_owner_factor_truncate BEFORE TRUNCATE ON public.accounts_ownerauthenticator
FOR EACH STATEMENT EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE TRIGGER accounts_owner_command_immutable BEFORE UPDATE OR DELETE
ON public.accounts_ownercommandreceipt
FOR EACH ROW EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE TRIGGER accounts_owner_command_truncate BEFORE TRUNCATE ON public.accounts_ownercommandreceipt
FOR EACH STATEMENT EXECUTE FUNCTION public.accounts_protect_support_history();
REVOKE EXECUTE ON FUNCTION public.accounts_guard_owner_factor() FROM PUBLIC;
"""

REVERSE_SQL = """
DROP TRIGGER accounts_owner_command_truncate ON public.accounts_ownercommandreceipt;
DROP TRIGGER accounts_owner_command_immutable ON public.accounts_ownercommandreceipt;
DROP TRIGGER accounts_owner_factor_truncate ON public.accounts_ownerauthenticator;
DROP TRIGGER accounts_owner_factor_delete ON public.accounts_ownerauthenticator;
DROP TRIGGER accounts_owner_factor_revision ON public.accounts_ownerauthenticator;
DROP FUNCTION public.accounts_guard_owner_factor();
"""


class Migration(migrations.Migration):
    dependencies = [("accounts", "0010_ownercommandreceipt")]
    operations = [migrations.RunSQL(SQL, reverse_sql=REVERSE_SQL)]
