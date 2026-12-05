from django.db import migrations

SQL = """
CREATE FUNCTION public.tickets_reject_self_support_reply() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.author_role = 'SUPPORT' AND EXISTS (
        SELECT FROM public.tickets_ticket
        WHERE id = NEW.ticket_id AND submitted_by_id = NEW.author_id
    ) THEN
        RAISE EXCEPTION 'A submitter cannot reply as support.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER tickets_self_support_reply BEFORE INSERT ON public.tickets_ticketmessage
FOR EACH ROW EXECUTE FUNCTION public.tickets_reject_self_support_reply();
REVOKE EXECUTE ON FUNCTION public.tickets_reject_self_support_reply() FROM PUBLIC;
"""

REVERSE_SQL = """
DROP TRIGGER tickets_self_support_reply ON public.tickets_ticketmessage;
DROP FUNCTION public.tickets_reject_self_support_reply();
"""


class Migration(migrations.Migration):
    dependencies = [("tickets", "0006_assignment_integrity")]
    operations = [migrations.RunSQL(SQL, reverse_sql=REVERSE_SQL)]
