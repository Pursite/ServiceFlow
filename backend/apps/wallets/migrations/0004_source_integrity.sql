ALTER TABLE public.bookings_bookingevent ADD CONSTRAINT booking_event_wallet_scope_uq UNIQUE (booking_id, id);
ALTER TABLE public.wallets_depositreservation
    ADD CONSTRAINT wallet_last_event_booking_fk FOREIGN KEY (booking_id, last_event_id)
        REFERENCES public.bookings_bookingevent (booking_id, id),
    ADD CONSTRAINT wallet_reservation_deadline_ck CHECK (release_at = appointment_ends_at + interval '72 hours');
ALTER TABLE public.wallets_compensationobligation
    ADD CONSTRAINT wallet_compensation_deadline_ck CHECK (due_at = assessed_at + interval '48 hours');

CREATE FUNCTION public.wallets_check_reservation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    booked public.bookings_booking%ROWTYPE;
    event public.bookings_bookingevent%ROWTYPE;
BEGIN
    SELECT * INTO STRICT booked FROM public.bookings_booking WHERE id = NEW.booking_id;
    SELECT * INTO STRICT event FROM public.bookings_bookingevent WHERE id = NEW.last_event_id;
    IF NOT EXISTS (
        SELECT FROM public.wallets_walletoperation o
        JOIN public.wallets_fundingevidence f ON f.reference = o.evidence_id
        WHERE o.id = NEW.origin_id AND o.kind = 'RESERVE' AND f.booking_id = booked.id
    )
    OR NEW.appointment_ends_at IS DISTINCT FROM
        (event.next_start + make_interval(mins => booked.duration_minutes))
    OR (NEW.terminal_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.wallets_walletoperation o
        JOIN public.wallets_walletoperation origin ON origin.id = NEW.origin_id
        WHERE o.id = NEW.terminal_id AND o.wallet_id = origin.wallet_id
          AND o.counterparty_id = origin.counterparty_id AND o.amount_tomans = origin.amount_tomans
          AND ((NEW.state = 'RELEASED' AND o.kind = 'RELEASE' AND o.source = booked.id)
            OR (NEW.state = 'REFUNDED' AND o.kind IN ('MUTUAL_REFUND', 'PROVIDER_REFUND')
                AND o.booking_event_id = NEW.last_event_id))
    )) THEN
        RAISE EXCEPTION 'wallet_reservation_binding_invalid' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.booking_id <> NEW.booking_id OR OLD.origin_id <> NEW.origin_id OR OLD.state <> 'RESERVED' THEN
            RAISE EXCEPTION 'wallet_reservation_immutable' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.wallets_check_obligation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.wallets_depositreservation r
        JOIN public.bookings_booking b ON b.id = r.booking_id
        JOIN public.bookings_bookingevent e ON e.id = r.last_event_id
        JOIN public.wallets_walletoperation o ON o.id = r.terminal_id
        WHERE r.booking_id = NEW.reservation_id AND r.state = 'REFUNDED'
          AND b.tenant_id = NEW.tenant_id AND b.customer_id = NEW.customer_id
          AND o.id = NEW.assessment_id AND o.kind = 'PROVIDER_REFUND'
          AND o.compensation_tomans = NEW.amount_tomans AND e.recorded_at = NEW.assessed_at
    )
    OR (NEW.settlement_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.wallets_walletoperation s
        JOIN public.wallets_walletoperation a ON a.id = NEW.assessment_id
        WHERE s.id = NEW.settlement_id AND s.kind = 'SETTLE' AND s.source = NEW.id
          AND s.wallet_id = a.wallet_id AND s.counterparty_id = a.counterparty_id
          AND s.amount_tomans = NEW.amount_tomans AND s.recorded_at = NEW.settled_at
    )) THEN
        RAISE EXCEPTION 'wallet_compensation_binding_invalid' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.settled_at IS NOT NULL OR (OLD.id, OLD.reservation_id, OLD.tenant_id, OLD.customer_id,
              OLD.assessment_id, OLD.amount_tomans, OLD.assessed_at, OLD.due_at)
              IS DISTINCT FROM (NEW.id, NEW.reservation_id, NEW.tenant_id, NEW.customer_id,
              NEW.assessment_id, NEW.amount_tomans, NEW.assessed_at, NEW.due_at) THEN
            RAISE EXCEPTION 'wallet_compensation_immutable' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.wallets_check_posting_scope() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    entry public.wallets_walletoperation%ROWTYPE;
    account public.wallets_ledgeraccount%ROWTYPE;
    source_method text;
    expected_side text;
    expected_amount bigint;
BEGIN
    SELECT * INTO STRICT account FROM public.wallets_ledgeraccount WHERE id = NEW.account_id;
    SELECT * INTO STRICT entry FROM public.wallets_walletoperation WHERE id = NEW.journal_id;
    IF entry.kind = 'TOP_UP' AND account.wallet_id IS NULL AND account.kind = 'CLEARING' THEN
        expected_side := 'D';
    ELSIF entry.kind = 'TOP_UP' AND account.wallet_id = entry.wallet_id AND account.kind IN ('PERSONAL', 'TENANT_FUNDS') THEN
        expected_side := 'C';
    ELSIF entry.kind = 'RESERVE' THEN
        SELECT method INTO source_method FROM public.wallets_fundingevidence WHERE reference = entry.evidence_id;
        IF account.wallet_id = entry.wallet_id AND account.kind = 'TENANT_RESERVED' THEN
            expected_side := 'C';
        ELSIF (source_method = 'GATEWAY' AND account.kind = 'CLEARING')
           OR (source_method = 'WALLET' AND account.wallet_id = entry.counterparty_id AND account.kind = 'PERSONAL') THEN
            expected_side := 'D';
        END IF;
    ELSIF entry.kind = 'RELEASE' AND account.wallet_id = entry.wallet_id THEN
        expected_side := CASE account.kind WHEN 'TENANT_RESERVED' THEN 'D' WHEN 'TENANT_FUNDS' THEN 'C' END;
    ELSIF entry.kind = 'SETTLE' THEN
        IF account.wallet_id = entry.wallet_id AND account.kind IN ('TENANT_FUNDS', 'PAYABLE') THEN
            expected_side := 'D';
        ELSIF account.wallet_id = entry.counterparty_id AND account.kind IN ('PERSONAL', 'RECEIVABLE') THEN
            expected_side := 'C';
        END IF;
    ELSIF entry.kind IN ('MUTUAL_REFUND', 'PROVIDER_REFUND') THEN
        IF account.wallet_id = entry.wallet_id AND account.kind = 'TENANT_RESERVED' THEN
            expected_side := 'D';
        ELSIF account.wallet_id = entry.counterparty_id AND account.kind = 'PERSONAL' THEN
            expected_side := 'C';
        ELSIF account.wallet_id = entry.wallet_id AND account.kind = 'PAYABLE' THEN
            expected_side := 'C';
            expected_amount := entry.compensation_tomans;
        ELSIF account.wallet_id = entry.counterparty_id AND account.kind = 'RECEIVABLE' THEN
            expected_side := 'D';
            expected_amount := entry.compensation_tomans;
        END IF;
    END IF;
    IF expected_side IS DISTINCT FROM NEW.side::text
       OR NEW.amount_tomans <> coalesce(expected_amount, entry.amount_tomans) THEN
        RAISE EXCEPTION 'wallet_posting_scope_invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.wallets_check_reservation(), public.wallets_check_obligation(),
    public.wallets_check_posting_scope() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER wallets_reservation_source AFTER INSERT OR UPDATE ON public.wallets_depositreservation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_check_reservation();
CREATE CONSTRAINT TRIGGER wallets_compensation_source AFTER INSERT OR UPDATE ON public.wallets_compensationobligation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_check_obligation();
CREATE CONSTRAINT TRIGGER wallets_posting_scope AFTER INSERT ON public.wallets_ledgerposting
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_check_posting_scope();
