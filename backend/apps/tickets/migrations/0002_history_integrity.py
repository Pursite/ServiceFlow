from django.db import migrations

SQL = """
CREATE FUNCTION public.tickets_reject_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    RAISE EXCEPTION 'Ticket history is immutable.' USING ERRCODE = '23514';
END;
$$;

CREATE FUNCTION public.tickets_guard_ticket() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.revision <> 1 OR NEW.updated_at <> NEW.created_at THEN
            RAISE EXCEPTION 'A ticket must start open.' USING ERRCODE = '23514';
        END IF;
    ELSIF ROW(NEW.id, NEW.submitted_by_id, NEW.category, NEW.description, NEW.created_at,
              NEW.submission_key, NEW.fingerprint, NEW.fingerprint_key_id,
              NEW.fingerprint_version, NEW.has_attachment)
           IS DISTINCT FROM
          ROW(OLD.id, OLD.submitted_by_id, OLD.category, OLD.description, OLD.created_at,
              OLD.submission_key, OLD.fingerprint, OLD.fingerprint_key_id,
              OLD.fingerprint_version, OLD.has_attachment)
          OR NEW.revision <> OLD.revision + 1 OR NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'Invalid ticket change.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.tickets_guard_attachment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.ticket_id IS NOT NULL THEN
            RAISE EXCEPTION 'Attached ticket media is immutable.' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.ticket_id IS NOT NULL OR NEW.stored_at IS NOT NULL THEN
            RAISE EXCEPTION 'Ticket media must be reserved first.' USING ERRCODE = '23514';
        END IF;
    ELSIF OLD.ticket_id IS NOT NULL
       OR (OLD.stored_at IS NOT NULL AND NEW.stored_at IS DISTINCT FROM OLD.stored_at)
       OR (NEW.ticket_id IS NOT NULL AND OLD.stored_at IS NULL)
       OR ROW(NEW.id, NEW.uploader_id, NEW.content_type, NEW.byte_size, NEW.width,
              NEW.height, NEW.created_at)
          IS DISTINCT FROM
          ROW(OLD.id, OLD.uploader_id, OLD.content_type, OLD.byte_size, OLD.width,
              OLD.height, OLD.created_at) THEN
        RAISE EXCEPTION 'Invalid ticket media change.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.tickets_check_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    identifier uuid;
    record public.tickets_ticket%ROWTYPE;
BEGIN
    IF TG_TABLE_NAME = 'tickets_ticket' THEN
        identifier := NEW.id;
    ELSE
        identifier := NEW.ticket_id;
    END IF;
    IF identifier IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT * INTO STRICT record FROM public.tickets_ticket WHERE id = identifier;
    IF (SELECT count(*) FROM public.tickets_ticketevent WHERE ticket_id = identifier)
        <> record.revision
       OR NOT EXISTS (
           SELECT FROM public.tickets_ticketevent
           WHERE ticket_id = identifier AND revision = 1 AND actor_id = record.submitted_by_id
             AND occurred_at = record.created_at
       )
       OR NOT EXISTS (
           SELECT FROM public.tickets_ticketevent
           WHERE ticket_id = identifier AND revision = record.revision AND status = record.status
             AND occurred_at = record.updated_at
       )
       OR EXISTS (
           SELECT FROM public.tickets_ticketevent event
           LEFT JOIN public.tickets_ticketevent prior
               ON prior.ticket_id = event.ticket_id AND prior.revision = event.revision - 1
           WHERE event.ticket_id = identifier AND event.revision > 1
             AND (prior.id IS NULL OR prior.occurred_at > event.occurred_at)
       )
       OR record.has_attachment <> EXISTS (
           SELECT FROM public.tickets_ticketattachment
           WHERE ticket_id = identifier AND uploader_id = record.submitted_by_id
             AND stored_at <= record.created_at
       )
       OR EXISTS (
           SELECT FROM public.tickets_ticketattachment
           WHERE ticket_id = identifier
             AND (uploader_id <> record.submitted_by_id OR stored_at > record.created_at)
       ) THEN
        RAISE EXCEPTION 'Ticket history or attachment does not match the ticket.'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER tickets_ticket_guard BEFORE INSERT OR UPDATE ON public.tickets_ticket
FOR EACH ROW EXECUTE FUNCTION public.tickets_guard_ticket();
CREATE TRIGGER tickets_ticket_delete BEFORE DELETE ON public.tickets_ticket
FOR EACH ROW EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE TRIGGER tickets_event_mutation BEFORE UPDATE OR DELETE ON public.tickets_ticketevent
FOR EACH ROW EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE TRIGGER tickets_event_truncate BEFORE TRUNCATE ON public.tickets_ticketevent
FOR EACH STATEMENT EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE TRIGGER tickets_media_guard BEFORE INSERT OR UPDATE OR DELETE
ON public.tickets_ticketattachment FOR EACH ROW EXECUTE FUNCTION public.tickets_guard_attachment();
CREATE TRIGGER tickets_media_truncate BEFORE TRUNCATE ON public.tickets_ticketattachment
FOR EACH STATEMENT EXECUTE FUNCTION public.tickets_reject_mutation();

CREATE CONSTRAINT TRIGGER tickets_history_ticket AFTER INSERT OR UPDATE ON public.tickets_ticket
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tickets_check_history();
CREATE CONSTRAINT TRIGGER tickets_history_event AFTER INSERT ON public.tickets_ticketevent
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tickets_check_history();
CREATE CONSTRAINT TRIGGER tickets_history_media AFTER UPDATE ON public.tickets_ticketattachment
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.ticket_id IS NOT NULL)
EXECUTE FUNCTION public.tickets_check_history();

REVOKE EXECUTE ON FUNCTION public.tickets_reject_mutation(), public.tickets_guard_ticket(),
    public.tickets_guard_attachment(), public.tickets_check_history() FROM PUBLIC;
"""

REVERSE_SQL = """
DROP TRIGGER tickets_history_media ON public.tickets_ticketattachment;
DROP TRIGGER tickets_history_event ON public.tickets_ticketevent;
DROP TRIGGER tickets_history_ticket ON public.tickets_ticket;
DROP TRIGGER tickets_media_truncate ON public.tickets_ticketattachment;
DROP TRIGGER tickets_media_guard ON public.tickets_ticketattachment;
DROP TRIGGER tickets_event_truncate ON public.tickets_ticketevent;
DROP TRIGGER tickets_event_mutation ON public.tickets_ticketevent;
DROP TRIGGER tickets_ticket_delete ON public.tickets_ticket;
DROP TRIGGER tickets_ticket_guard ON public.tickets_ticket;
DROP FUNCTION public.tickets_check_history(), public.tickets_guard_attachment(),
    public.tickets_guard_ticket(), public.tickets_reject_mutation();
"""


class Migration(migrations.Migration):
    dependencies = [("tickets", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE_SQL)]
