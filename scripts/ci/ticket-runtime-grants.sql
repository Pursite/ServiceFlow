GRANT USAGE ON SCHEMA public TO serviceflow_ticket_runtime;
GRANT SELECT, INSERT, UPDATE ON public.tickets_ticket TO serviceflow_ticket_runtime;
GRANT SELECT, INSERT ON public.tickets_ticketevent TO serviceflow_ticket_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.tickets_ticketattachment TO serviceflow_ticket_runtime;
GRANT USAGE ON SEQUENCE public.tickets_ticketevent_id_seq TO serviceflow_ticket_runtime;
GRANT SELECT, INSERT ON public.tickets_ticketmessage TO serviceflow_ticket_runtime;
GRANT SELECT, INSERT ON public.tickets_ticketassignmentevent TO serviceflow_ticket_runtime;
GRANT USAGE ON SEQUENCE public.tickets_ticketassignmentevent_id_seq TO serviceflow_ticket_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.tickets_ticketreadstate TO serviceflow_ticket_runtime;
