from django.db import migrations

SQL = """
CREATE FUNCTION public.accounts_protect_support_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Support authorization history is immutable.' USING ERRCODE = '23514';
END;
$$;

CREATE FUNCTION public.accounts_check_support_grant() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    identifier bigint;
    grant_row public.accounts_platformsupportgrant%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME = 'accounts_platformsupportgrant' THEN
        identifier := NEW.user_id;
        IF TG_OP = 'UPDATE' THEN
            IF NEW.user_id <> OLD.user_id OR NEW.revision <> OLD.revision + 1
               OR NEW.updated_at < OLD.updated_at THEN
                RAISE EXCEPTION 'Invalid support grant change.' USING ERRCODE = '23514';
            END IF;
        ELSIF NEW.revision <> 1 THEN
            RAISE EXCEPTION 'Invalid first support grant.' USING ERRCODE = '23514';
        END IF;
    ELSE
        identifier := NEW.grant_id;
    END IF;
    SELECT * INTO STRICT grant_row FROM public.accounts_platformsupportgrant WHERE user_id = identifier;
    IF (SELECT count(*) FROM public.accounts_platformsupportgrantevent WHERE grant_id = identifier)
       <> grant_row.revision
       OR NOT EXISTS (
           SELECT FROM public.accounts_platformsupportgrantevent
            WHERE grant_id = identifier AND revision = grant_row.revision
            AND status = grant_row.status AND occurred_at = grant_row.updated_at
       )
       OR EXISTS (
           SELECT FROM public.accounts_platformsupportgrantevent event
           LEFT JOIN public.accounts_platformsupportgrantevent prior
             ON prior.grant_id = event.grant_id AND prior.revision = event.revision - 1
           WHERE event.grant_id = identifier AND event.revision > 1
             AND (prior.id IS NULL OR prior.status <> event.previous_status
                  OR prior.occurred_at > event.occurred_at)
       ) THEN
        RAISE EXCEPTION 'Support grant must match its history.' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER accounts_support_grant_delete BEFORE DELETE ON public.accounts_platformsupportgrant
FOR EACH ROW EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE TRIGGER accounts_support_grant_truncate BEFORE TRUNCATE ON public.accounts_platformsupportgrant
FOR EACH STATEMENT EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE TRIGGER accounts_support_event_mutation BEFORE UPDATE OR DELETE
ON public.accounts_platformsupportgrantevent
FOR EACH ROW EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE TRIGGER accounts_support_event_truncate BEFORE TRUNCATE ON public.accounts_platformsupportgrantevent
FOR EACH STATEMENT EXECUTE FUNCTION public.accounts_protect_support_history();
CREATE CONSTRAINT TRIGGER accounts_support_grant_history AFTER INSERT OR UPDATE
ON public.accounts_platformsupportgrant DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.accounts_check_support_grant();
CREATE CONSTRAINT TRIGGER accounts_support_event_history AFTER INSERT ON public.accounts_platformsupportgrantevent
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.accounts_check_support_grant();
REVOKE EXECUTE ON FUNCTION public.accounts_check_support_grant(),
    public.accounts_protect_support_history() FROM PUBLIC;
"""


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_platform_support")]
    operations = [migrations.RunSQL(SQL)]
