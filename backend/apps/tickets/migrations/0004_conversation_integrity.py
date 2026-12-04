from django.db import migrations

SQL = """
CREATE OR REPLACE FUNCTION public.tickets_guard_ticket() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.revision <> 1 OR NEW.updated_at <> NEW.created_at OR NEW.last_message_at IS NOT NULL THEN
            RAISE EXCEPTION 'A ticket must start open.' USING ERRCODE = '23514';
        END IF;
    ELSIF ROW(NEW.id, NEW.submitted_by_id, NEW.category, NEW.description, NEW.created_at,
              NEW.submission_key, NEW.fingerprint, NEW.fingerprint_key_id,
              NEW.fingerprint_version, NEW.has_attachment)
           IS DISTINCT FROM
          ROW(OLD.id, OLD.submitted_by_id, OLD.category, OLD.description, OLD.created_at,
              OLD.submission_key, OLD.fingerprint, OLD.fingerprint_key_id,
              OLD.fingerprint_version, OLD.has_attachment)
          OR NEW.updated_at < OLD.updated_at
          OR OLD.status = 'CLOSED'
          OR (NEW.status <> OLD.status AND NEW.revision <> OLD.revision + 1)
          OR (NEW.status = OLD.status AND (NEW.revision <> OLD.revision OR NEW.updated_at <> OLD.updated_at))
          OR (NEW.last_message_at IS DISTINCT FROM OLD.last_message_at
              AND (NEW.last_message_at IS NULL OR NEW.last_message_at < OLD.last_message_at))
          OR (NEW.last_support_reply_at IS DISTINCT FROM OLD.last_support_reply_at
              AND (NEW.last_support_reply_at IS NULL OR NEW.last_support_reply_at < OLD.last_support_reply_at
                   OR NEW.timeout_hours <> 3
                   OR NEW.status <> 'IN_REVIEW' OR NEW.last_message_at <> NEW.last_support_reply_at))
          OR (NEW.last_support_reply_at IS NOT DISTINCT FROM OLD.last_support_reply_at
              AND NEW.timeout_hours < OLD.timeout_hours)
          OR (NEW.status = 'CLOSED'
              AND (NEW.last_message_at, NEW.last_support_reply_at, NEW.auto_close_at, NEW.timeout_hours)
                  IS DISTINCT FROM
                  (OLD.last_message_at, OLD.last_support_reply_at, OLD.auto_close_at, OLD.timeout_hours))
          THEN
        RAISE EXCEPTION 'Invalid ticket change.' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.last_support_reply_at = OLD.last_support_reply_at
       AND NEW.timeout_hours > OLD.timeout_hours AND OLD.auto_close_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'Ticket deadline elapsed.' USING ERRCODE = '23514',
            CONSTRAINT = 'tickets_reply_expired';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION public.tickets_check_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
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
             AND (prior.id IS NULL OR prior.status <> event.previous_status OR prior.occurred_at > event.occurred_at)
       )
       OR record.last_message_at IS DISTINCT FROM (
           SELECT max(created_at) FROM public.tickets_ticketmessage WHERE ticket_id = identifier
       )
       OR record.last_support_reply_at IS DISTINCT FROM (
           SELECT max(created_at) FROM public.tickets_ticketmessage
           WHERE ticket_id = identifier AND author_role = 'SUPPORT'
       )
       OR record.auto_close_at IS DISTINCT FROM
           record.last_support_reply_at + make_interval(hours => record.timeout_hours::int)
       OR EXISTS (
           SELECT FROM public.tickets_ticketevent
           WHERE ticket_id = identifier AND status = 'CLOSED' AND (
                (origin = 'SYSTEM' AND (record.auto_close_at IS NULL OR occurred_at < record.auto_close_at))
                OR (origin = 'HUMAN' AND occurred_at >= record.auto_close_at)
           )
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


CREATE FUNCTION public.tickets_guard_reply() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    thread public.tickets_ticket%ROWTYPE;
BEGIN
    SELECT * INTO STRICT thread FROM public.tickets_ticket WHERE id = NEW.ticket_id FOR UPDATE;
    IF thread.status = 'CLOSED' OR thread.auto_close_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'Ticket deadline elapsed.' USING ERRCODE = '23514',
            CONSTRAINT = 'tickets_reply_expired';
    END IF;
    IF (NEW.author_role = 'CUSTOMER' AND NEW.author_id <> thread.submitted_by_id)
       OR NEW.created_at < thread.created_at OR NEW.created_at < thread.last_message_at
       OR NEW.created_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Ticket reply has invalid author or time.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER tickets_reply_guard BEFORE INSERT ON public.tickets_ticketmessage
FOR EACH ROW EXECUTE FUNCTION public.tickets_guard_reply();
CREATE TRIGGER tickets_reply_mutation BEFORE UPDATE OR DELETE ON public.tickets_ticketmessage
FOR EACH ROW EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE TRIGGER tickets_reply_truncate BEFORE TRUNCATE ON public.tickets_ticketmessage
FOR EACH STATEMENT EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE TRIGGER tickets_ticket_truncate BEFORE TRUNCATE ON public.tickets_ticket
FOR EACH STATEMENT EXECUTE FUNCTION public.tickets_reject_mutation();
CREATE CONSTRAINT TRIGGER tickets_history_reply AFTER INSERT ON public.tickets_ticketmessage
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tickets_check_history();
REVOKE EXECUTE ON FUNCTION public.tickets_guard_reply() FROM PUBLIC;
"""


class Migration(migrations.Migration):
    dependencies = [("tickets", "0003_conversations")]
    operations = [migrations.RunSQL(SQL)]
