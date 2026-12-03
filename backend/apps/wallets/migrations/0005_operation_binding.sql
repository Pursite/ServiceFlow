CREATE FUNCTION public.wallets_verify_operation_source() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    booked public.bookings_booking%ROWTYPE;
    event public.bookings_bookingevent%ROWTYPE;
    deposit_amount bigint;
    accepted_book_kind text;
BEGIN
    IF NEW.kind <> 'PROVIDER_REFUND' AND (NEW.compensation_tomans <> 0 OR NEW.historical_difference) THEN
        RAISE EXCEPTION 'wallet_operation_compensation_invalid' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'TOP_UP' THEN
        IF NEW.evidence_id IS DISTINCT FROM NEW.source OR NEW.counterparty_id IS NOT NULL
           OR NEW.booking_event_id IS NOT NULL OR NEW.actor_id IS NOT NULL
           OR NOT EXISTS (
               SELECT FROM public.wallets_fundingevidence f
               WHERE f.reference = NEW.evidence_id AND f.purpose = 'TOP_UP'
                 AND f.wallet_id = NEW.wallet_id AND f.amount_tomans = NEW.amount_tomans
           ) THEN
            RAISE EXCEPTION 'wallet_operation_evidence_invalid' USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    IF NEW.kind = 'SETTLE' THEN
        IF NEW.evidence_id IS NOT NULL OR NEW.booking_event_id IS NOT NULL
           OR NOT EXISTS (
               SELECT FROM public.wallets_compensationobligation
               WHERE id = NEW.source AND settlement_id = NEW.id
           ) THEN
            RAISE EXCEPTION 'wallet_operation_settlement_invalid' USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    IF NEW.kind = 'RELEASE' THEN
        IF NEW.evidence_id IS NOT NULL OR NEW.booking_event_id IS NOT NULL OR NEW.actor_id IS NOT NULL
           OR NOT EXISTS (
               SELECT FROM public.wallets_depositreservation
               WHERE booking_id = NEW.source AND terminal_id = NEW.id AND state = 'RELEASED'
           ) THEN
            RAISE EXCEPTION 'wallet_operation_release_invalid' USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    SELECT * INTO STRICT event FROM public.bookings_bookingevent WHERE id = NEW.booking_event_id;
    SELECT * INTO STRICT booked FROM public.bookings_booking WHERE id = event.booking_id;
    accepted_book_kind := CASE event.kind
        WHEN 'confirmed' THEN 'RESERVE'
        WHEN 'rescheduled' THEN 'RESCHEDULE'
        WHEN 'mutually_cancelled' THEN 'MUTUAL_REFUND'
        WHEN 'provider_cancelled' THEN 'PROVIDER_REFUND'
        WHEN 'recovery_cancelled' THEN 'PROVIDER_REFUND'
        WHEN 'customer_cancelled' THEN 'CUSTOMER_CANCEL' END;
    IF NEW.kind IS DISTINCT FROM accepted_book_kind OR NEW.source <> event.id
       OR NEW.actor_id IS DISTINCT FROM event.actor_id OR NEW.correlation_id <> event.correlation_id
       OR NOT EXISTS (SELECT FROM public.wallets_wallet WHERE id = NEW.wallet_id AND tenant_id = booked.tenant_id)
       OR NOT EXISTS (SELECT FROM public.wallets_wallet WHERE id = NEW.counterparty_id AND user_id = booked.customer_id)
       OR NOT EXISTS (SELECT FROM public.wallets_depositreservation WHERE booking_id = booked.id)
    THEN
        RAISE EXCEPTION 'wallet_operation_booking_invalid' USING ERRCODE = '23514';
    END IF;
    SELECT o.amount_tomans INTO STRICT deposit_amount
      FROM public.wallets_depositreservation r JOIN public.wallets_walletoperation o ON o.id = r.origin_id
      WHERE r.booking_id = booked.id;
    IF NEW.amount_tomans <> deposit_amount THEN
        RAISE EXCEPTION 'wallet_operation_amount_invalid' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'RESERVE' THEN
        IF NOT EXISTS (
            SELECT FROM public.wallets_fundingevidence f
            WHERE f.reference = NEW.evidence_id AND f.reference = booked.verified_receipt
              AND f.reference = event.receipt_reference AND f.purpose = 'BOOKING'
              AND f.booking_id = booked.id AND f.amount_tomans = booked.verified_deposit_tomans
              AND f.amount_tomans = event.receipt_amount_tomans AND f.amount_tomans = NEW.amount_tomans
              AND f.total_tomans = booked.total_tomans AND f.price_unit = booked.price_unit
              AND f.deposit_policy = booked.deposit_policy
        ) THEN
            RAISE EXCEPTION 'wallet_operation_evidence_invalid' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.evidence_id IS NOT NULL THEN
        RAISE EXCEPTION 'wallet_operation_evidence_invalid' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'PROVIDER_REFUND' AND NEW.compensation_tomans <> 0
       AND NOT EXISTS (
           SELECT FROM public.wallets_compensationobligation
           WHERE assessment_id = NEW.id AND amount_tomans = NEW.compensation_tomans
       ) THEN
        RAISE EXCEPTION 'wallet_operation_liability_missing' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.wallets_verify_operation_source() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER wallets_operation_source AFTER INSERT ON public.wallets_walletoperation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_verify_operation_source();
