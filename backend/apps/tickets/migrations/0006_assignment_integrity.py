from django.db import migrations

SQL = """
CREATE FUNCTION public.tickets_guard_assignment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.assignment_revision <> 0 OR NEW.assigned_grant_id IS NOT NULL THEN
            RAISE EXCEPTION 'A new ticket must be unassigned.' USING ERRCODE = '23514';
        END IF;
    ELSIF (NEW.assigned_grant_id, NEW.assigned_grant_revision)
          IS DISTINCT FROM (OLD.assigned_grant_id, OLD.assigned_grant_revision) THEN
        IF OLD.status = 'CLOSED' OR NEW.status = 'CLOSED'
           OR OLD.auto_close_at <= clock_timestamp() THEN
            RAISE EXCEPTION 'Closed ticket cannot be assigned.' USING ERRCODE = '23514',
                CONSTRAINT = 'tickets_assignment_closed';
        END IF;
        IF NEW.assignment_revision <> OLD.assignment_revision + 1 THEN
            RAISE EXCEPTION 'Invalid assignment revision.' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.assignment_revision <> OLD.assignment_revision THEN
        RAISE EXCEPTION 'Invalid assignment revision.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.tickets_check_assignment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    identifier uuid;
    thread public.tickets_ticket%ROWTYPE;
    event public.tickets_ticketassignmentevent%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME = 'tickets_ticket' THEN
        identifier := NEW.id;
    ELSE
        identifier := NEW.ticket_id;
    END IF;
    SELECT * INTO STRICT thread FROM public.tickets_ticket WHERE id = identifier;
    SELECT * INTO event FROM public.tickets_ticketassignmentevent
        WHERE ticket_id = identifier ORDER BY revision DESC LIMIT 1;
    IF COALESCE(event.revision, 0) <> thread.assignment_revision
       OR (event.next_grant_id, event.next_grant_revision)
          IS DISTINCT FROM (thread.assigned_grant_id, thread.assigned_grant_revision)
       OR EXISTS (
           SELECT FROM public.tickets_ticketassignmentevent entry
           LEFT JOIN public.tickets_ticketassignmentevent prior
               ON prior.ticket_id = identifier AND prior.revision = entry.revision - 1
           WHERE entry.ticket_id = identifier AND (
                (entry.revision > 1 AND prior.id IS NULL)
                OR (entry.previous_grant_id, entry.previous_grant_revision)
                   IS DISTINCT FROM (prior.next_grant_id, prior.next_grant_revision)
                OR (entry.previous_grant_id, entry.previous_grant_revision)
                   IS NOT DISTINCT FROM (entry.next_grant_id, entry.next_grant_revision)
                OR entry.next_grant_id = thread.submitted_by_id
                OR entry.occurred_at < COALESCE(prior.occurred_at, thread.created_at)
           )
       ) THEN
        RAISE EXCEPTION 'Assignment must match its history.' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER tickets_assignment_guard BEFORE INSERT OR UPDATE OF
assigned_grant_id, assigned_grant_revision, assignment_revision ON public.tickets_ticket
FOR EACH ROW EXECUTE FUNCTION public.tickets_guard_assignment();
CREATE CONSTRAINT TRIGGER tickets_assignment_ticket_history AFTER INSERT OR UPDATE OF
assigned_grant_id, assigned_grant_revision, assignment_revision ON public.tickets_ticket
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tickets_check_assignment();
CREATE CONSTRAINT TRIGGER tickets_assignment_event_history AFTER INSERT ON public.tickets_ticketassignmentevent
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tickets_check_assignment();
CREATE TRIGGER tickets_assignment_event_mutation BEFORE UPDATE OR DELETE
ON public.tickets_ticketassignmentevent
FOR EACH ROW EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE TRIGGER tickets_assignment_event_truncate BEFORE TRUNCATE ON public.tickets_ticketassignmentevent
FOR EACH STATEMENT EXECUTE FUNCTION public.tickets_reject_mutation();
REVOKE EXECUTE ON FUNCTION public.tickets_guard_assignment(), public.tickets_check_assignment()
FROM PUBLIC;
"""


class Migration(migrations.Migration):
    dependencies = [("tickets", "0005_ticketassignmentevent_ticketreadstate_and_more")]
    operations = [migrations.RunSQL(SQL)]
