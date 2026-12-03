CREATE FUNCTION public.payments_stage_evidence(p_receipt uuid, p_purpose text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE receipt public.payments_paymentreceipt%ROWTYPE;
DECLARE attempt public.payments_paymentattempt%ROWTYPE;
DECLARE terms public.payments_paymentintent%ROWTYPE;
DECLARE wallet uuid;
BEGIN
    SELECT * INTO STRICT receipt FROM public.payments_paymentreceipt WHERE id = p_receipt FOR UPDATE;
    SELECT * INTO STRICT attempt FROM public.payments_paymentattempt WHERE id = receipt.attempt_id;
    SELECT * INTO STRICT terms FROM public.payments_paymentintent WHERE id = attempt.intent_id;
    wallet := terms.wallet_id;
    IF p_purpose = 'BOOKING_RETURN' THEN
        SELECT w.id INTO STRICT wallet FROM public.wallets_wallet w WHERE w.user_id = terms.payer_id;
    END IF;
    INSERT INTO public.wallets_fundingevidence
      (reference, purpose, method, wallet_id, booking_id, amount_tomans,
       total_tomans, deposit_policy, price_unit, verified_at)
    VALUES (receipt.id, p_purpose, attempt.method, wallet, terms.booking_id, receipt.principal_tomans,
            terms.accepted_total_tomans, terms.deposit_policy, terms.price_unit, receipt.verified_at)
    ON CONFLICT (reference) DO NOTHING;
    IF NOT EXISTS (SELECT FROM public.wallets_fundingevidence
                   WHERE reference = receipt.id AND purpose = p_purpose) THEN
        RAISE EXCEPTION 'payment_evidence_disposition_conflict' USING ERRCODE = '23514';
    END IF;
    RETURN receipt.id;
END $$;

CREATE FUNCTION public.payments_match_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE receipt public.payments_paymentreceipt%ROWTYPE;
DECLARE attempt public.payments_paymentattempt%ROWTYPE;
DECLARE terms public.payments_paymentintent%ROWTYPE;
BEGIN
    SELECT * INTO receipt FROM public.payments_paymentreceipt WHERE id = NEW.reference;
    IF NOT FOUND THEN
        -- Pre-existing fixture and legacy proof is never usable for checkout or an alternative credit.
        IF NEW.purpose = 'BOOKING_RETURN' OR EXISTS (
            SELECT FROM public.bookings_booking WHERE id = NEW.booking_id AND admission_mode = 'CHECKOUT'
        ) THEN
            RAISE EXCEPTION 'payment_evidence_requires_receipt' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT attempt FROM public.payments_paymentattempt WHERE id = receipt.attempt_id;
    SELECT * INTO STRICT terms FROM public.payments_paymentintent WHERE id = attempt.intent_id;
    IF NEW.amount_tomans <> receipt.principal_tomans OR NEW.amount_tomans <> terms.amount_tomans
       OR NEW.method <> attempt.method OR NEW.price_unit <> terms.price_unit
       OR NEW.verified_at <> receipt.verified_at OR NEW.booking_id IS DISTINCT FROM terms.booking_id
       OR NEW.total_tomans IS DISTINCT FROM terms.accepted_total_tomans
       OR NEW.deposit_policy <> terms.deposit_policy
       OR (terms.booking_id IS NOT NULL AND NEW.amount_tomans <>
           10 * ((terms.accepted_total_tomans * 10 + 999) / 1000))
       OR NOT (
           (NEW.purpose = 'TOP_UP' AND terms.booking_id IS NULL AND NEW.wallet_id = terms.wallet_id)
           OR (NEW.purpose = 'BOOKING' AND NEW.wallet_id IS NULL AND EXISTS (
               SELECT FROM public.bookings_bookingevent b WHERE b.receipt_reference = receipt.id
                 AND b.booking_id = terms.booking_id AND b.kind = 'confirmed'
           ))
           OR (NEW.purpose = 'BOOKING_RETURN' AND NEW.method = 'GATEWAY' AND EXISTS (
               SELECT FROM public.wallets_wallet WHERE id = NEW.wallet_id AND user_id = terms.payer_id
           ) AND EXISTS (
               SELECT FROM public.bookings_bookingevent b WHERE b.receipt_reference = receipt.id
                 AND b.booking_id = terms.booking_id AND b.kind = 'confirmation_reconciliation_required'
           ))
       )
    THEN
        RAISE EXCEPTION 'payment_evidence_source_invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.wallets_return_booking_payment(p_receipt uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE evidence public.wallets_fundingevidence%ROWTYPE;
DECLARE event public.bookings_bookingevent%ROWTYPE;
DECLARE result uuid;
DECLARE stamp timestamptz;
BEGIN
    SELECT * INTO STRICT evidence FROM public.wallets_fundingevidence
    WHERE reference = p_receipt AND purpose = 'BOOKING_RETURN';
    SELECT * INTO STRICT event FROM public.bookings_bookingevent
    WHERE receipt_reference = p_receipt AND booking_id = evidence.booking_id
      AND kind = 'confirmation_reconciliation_required';
    PERFORM 1 FROM public.wallets_wallet WHERE id = evidence.wallet_id FOR UPDATE;
    PERFORM 1 FROM public.wallets_ledgeraccount
    WHERE wallet_id = evidence.wallet_id OR kind = 'CLEARING' ORDER BY id FOR UPDATE;
    SELECT id INTO result FROM public.wallets_walletoperation WHERE evidence_id = p_receipt;
    IF FOUND THEN RETURN result; END IF;
    result := gen_random_uuid();
    stamp := clock_timestamp();
    INSERT INTO public.wallets_walletoperation
      (id, kind, wallet_id, evidence_id, booking_event_id, source, amount_tomans,
       compensation_tomans, historical_difference, correlation_id, recorded_at, policy_version)
    VALUES (result, 'BOOKING_RETURN', evidence.wallet_id, evidence.reference, event.id,
            evidence.reference, evidence.amount_tomans, 0, false, event.correlation_id, stamp, 1);
    INSERT INTO public.wallets_journalentry (operation_id) VALUES (result);
    PERFORM public.wallets_post_line(result, NULL, 'CLEARING', 'D', evidence.amount_tomans);
    PERFORM public.wallets_post_line(result, evidence.wallet_id, 'PERSONAL', 'C', evidence.amount_tomans);
    UPDATE public.wallets_journalentry SET sealed_at = stamp WHERE operation_id = result;
    RETURN result;
END $$;

CREATE FUNCTION public.payments_protect_disposition() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE receipt uuid;
DECLARE bound public.payments_paymentapplication%ROWTYPE;
DECLARE terms public.payments_paymentintent%ROWTYPE;
DECLARE operation public.wallets_walletoperation%ROWTYPE;
DECLARE method text;
BEGIN
    receipt := CASE WHEN TG_TABLE_NAME = 'payments_paymentreceipt' THEN
        (to_jsonb(NEW)->>'id')::uuid WHEN TG_TABLE_NAME = 'wallets_fundingevidence' THEN
        (to_jsonb(NEW)->>'reference')::uuid ELSE (to_jsonb(NEW)->>'receipt_id')::uuid END;
    SELECT i.* INTO terms
    FROM public.payments_paymentreceipt r JOIN public.payments_paymentattempt a ON a.id = r.attempt_id
    JOIN public.payments_paymentintent i ON i.id = a.intent_id WHERE r.id = receipt;
    IF NOT FOUND THEN RETURN NULL; END IF;
    SELECT a.method INTO STRICT method FROM public.payments_paymentattempt a
      JOIN public.payments_paymentreceipt r ON r.attempt_id = a.id WHERE r.id = receipt;
    SELECT * INTO bound FROM public.payments_paymentapplication WHERE receipt_id = receipt;
    IF NOT FOUND THEN
        IF method = 'WALLET' OR TG_TABLE_NAME = 'wallets_fundingevidence' THEN
            RAISE EXCEPTION 'payment_receipt_application_required' USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    SELECT * INTO STRICT operation FROM public.wallets_walletoperation WHERE id = bound.operation_id;
    IF bound.intent_id <> terms.id OR operation.evidence_id IS DISTINCT FROM receipt
       OR bound.booking_event_id IS DISTINCT FROM operation.booking_event_id
       OR operation.amount_tomans <> terms.amount_tomans
       OR NOT (
            (bound.disposition = 'TOP_UP' AND operation.kind = 'TOP_UP'
             AND operation.wallet_id = terms.wallet_id AND terms.booking_id IS NULL)
            OR (bound.disposition = 'BOOKING' AND operation.kind = 'RESERVE'
                AND EXISTS (SELECT FROM public.bookings_bookingevent b WHERE b.id = bound.booking_event_id
                            AND b.booking_id = terms.booking_id AND b.receipt_reference = receipt
                            AND b.kind = 'confirmed'))
            OR (bound.disposition = 'ALTERNATIVE_CREDIT' AND operation.kind = 'BOOKING_RETURN'
                AND method = 'GATEWAY' AND EXISTS (
                    SELECT FROM public.bookings_bookingevent b WHERE b.id = bound.booking_event_id
                    AND b.booking_id = terms.booking_id AND b.receipt_reference = receipt
                    AND b.kind = 'confirmation_reconciliation_required'
                ) AND EXISTS (
                    SELECT FROM public.wallets_wallet WHERE id = operation.wallet_id AND user_id = terms.payer_id
                ))
       )
    THEN
        RAISE EXCEPTION 'payment_application_source_invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION public.payments_check_booking_lifecycle() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE required_kind text;
BEGIN
    IF NOT EXISTS (SELECT FROM public.bookings_booking WHERE id = NEW.booking_id
                   AND admission_mode = 'CHECKOUT') THEN
        RETURN NULL;
    END IF;
    required_kind := CASE NEW.kind WHEN 'confirmed' THEN 'RESERVE'
        WHEN 'rescheduled' THEN 'RESCHEDULE' WHEN 'customer_cancelled' THEN 'CUSTOMER_CANCEL'
        WHEN 'provider_cancelled' THEN 'PROVIDER_REFUND' WHEN 'recovery_cancelled' THEN 'PROVIDER_REFUND'
        WHEN 'mutually_cancelled' THEN 'MUTUAL_REFUND' END;
    IF required_kind IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.wallets_walletoperation o WHERE o.booking_event_id = NEW.id
          AND o.kind = required_kind
    ) THEN
        RAISE EXCEPTION 'payment_booking_lifecycle_requires_wallet_operation' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER payments_evidence_matches BEFORE INSERT ON public.wallets_fundingevidence
    FOR EACH ROW EXECUTE FUNCTION public.payments_match_evidence();
CREATE CONSTRAINT TRIGGER payment_evidence_application AFTER INSERT ON public.wallets_fundingevidence
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.payments_protect_disposition();
CREATE CONSTRAINT TRIGGER payment_receipt_application AFTER INSERT ON public.payments_paymentreceipt
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.payments_protect_disposition();
CREATE CONSTRAINT TRIGGER payment_disposition_application AFTER INSERT ON public.payments_paymentapplication
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.payments_protect_disposition();
CREATE CONSTRAINT TRIGGER payment_funded_booking_history AFTER INSERT ON public.bookings_bookingevent
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.payments_check_booking_lifecycle();

REVOKE EXECUTE ON FUNCTION public.payments_stage_evidence(uuid, text),
    public.payments_match_evidence(), public.wallets_return_booking_payment(uuid),
    public.payments_protect_disposition(), public.payments_check_booking_lifecycle() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.wallets_verify_operation_source() RETURNS trigger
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
    IF NEW.kind = 'BOOKING_RETURN' THEN
        IF NEW.evidence_id IS DISTINCT FROM NEW.source OR NEW.actor_id IS NOT NULL
           OR NEW.counterparty_id IS NOT NULL OR NOT EXISTS (
               SELECT FROM public.wallets_fundingevidence f
               JOIN public.bookings_bookingevent e ON e.id = NEW.booking_event_id
               WHERE f.reference = NEW.evidence_id AND f.purpose = 'BOOKING_RETURN'
                 AND f.wallet_id = NEW.wallet_id AND f.amount_tomans = NEW.amount_tomans
                 AND e.receipt_reference = f.reference AND e.booking_id = f.booking_id
                 AND e.kind = 'confirmation_reconciliation_required'
           ) THEN
            RAISE EXCEPTION 'wallet_operation_evidence_invalid' USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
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
