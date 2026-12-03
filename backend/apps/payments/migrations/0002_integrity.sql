CREATE FUNCTION public.payments_reject_history_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Payment history is immutable' USING ERRCODE = '23514';
END $$;

DO $$
DECLARE relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['paymentintent', 'paymentapplication', 'paymentevent',
                                     'paymentreceipt', 'paymentcommand', 'paymentcallback',
                                     'paymentattempt', 'reconciliationcase'] LOOP
        EXECUTE format('CREATE TRIGGER payments_no_truncate BEFORE TRUNCATE ON public.payments_%I
            FOR EACH STATEMENT EXECUTE FUNCTION public.payments_reject_history_change()', relation);
        EXECUTE format('CREATE TRIGGER payments_no_delete BEFORE DELETE ON public.payments_%I
            FOR EACH ROW EXECUTE FUNCTION public.payments_reject_history_change()', relation);
    END LOOP;
    FOREACH relation IN ARRAY ARRAY['paymentintent', 'paymentapplication', 'paymentevent',
                                     'paymentcommand', 'paymentcallback'] LOOP
        EXECUTE format('CREATE TRIGGER payments_no_update BEFORE UPDATE ON public.payments_%I
            FOR EACH ROW EXECUTE FUNCTION public.payments_reject_history_change()', relation);
    END LOOP;
END $$;

CREATE FUNCTION public.payments_check_intent() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.booking_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT FROM public.bookings_booking b WHERE b.id = NEW.booking_id
              AND b.customer_id = NEW.payer_id AND b.tenant_id = NEW.tenant_id
              AND b.admission_mode = 'CHECKOUT' AND b.state = 'HELD'
              AND b.total_tomans = NEW.accepted_total_tomans
              AND NEW.amount_tomans = 10 * ((b.total_tomans * 10 + 999) / 1000)
              AND b.deposit_policy = NEW.deposit_policy AND b.price_unit = NEW.price_unit
        ) THEN
            RAISE EXCEPTION 'payment_booking_terms_mismatch' USING ERRCODE = '23514';
        END IF;
    ELSIF NOT EXISTS (
        SELECT FROM public.wallets_wallet w WHERE w.id = NEW.wallet_id AND (
            (w.user_id = NEW.payer_id AND NEW.tenant_id IS NULL)
            OR (w.tenant_id = NEW.tenant_id AND EXISTS (
                SELECT FROM public.tenants_membership m WHERE m.tenant_id = NEW.tenant_id
                  AND m.user_id = NEW.payer_id AND m.role = 'OWNER' AND m.status = 'ACTIVE'
            ))
        )
    ) THEN
        RAISE EXCEPTION 'payment_wallet_scope_mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.payments_check_attempt() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE terms public.payments_paymentintent%ROWTYPE;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT * INTO STRICT terms FROM public.payments_paymentintent WHERE id = NEW.intent_id;
        IF NEW.state <> 'CREATED' OR NEW.revision <> 1 OR NEW.authority IS NOT NULL
           OR NEW.initiated_at IS NOT NULL OR NEW.provider_expires_at IS NOT NULL
           OR NEW.redirect_until IS NOT NULL OR NEW.claim IS NOT NULL
           OR (NEW.synthetic AND current_database() <> 'serviceflow_test_payments')
           OR (NEW.method = 'WALLET' AND terms.booking_id IS NULL)
           OR (NEW.method = 'GATEWAY' AND NOT (
               (NEW.provider = 'zarinpal-v4' AND NEW.gateway_unit = 'IRR'
                AND NEW.gateway_amount = 10 * terms.amount_tomans)
               OR (NEW.provider = 'fake' AND NEW.synthetic AND NEW.gateway_unit = 'TOMAN'
                   AND NEW.gateway_amount = terms.amount_tomans)))
           OR EXISTS (
               SELECT FROM public.payments_paymentreceipt r
               JOIN public.payments_paymentattempt a ON a.id = r.attempt_id
               WHERE a.intent_id = NEW.intent_id
           )
        THEN
            RAISE EXCEPTION 'payment_attempt_terms_mismatch' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - ARRAY['state', 'revision', 'authority', 'initiated_at', 'provider_expires_at',
                            'redirect_until', 'next_check_at', 'checks', 'claim', 'claimed_until'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['state', 'revision', 'authority', 'initiated_at', 'provider_expires_at',
                            'redirect_until', 'next_check_at', 'checks', 'claim', 'claimed_until'])
       OR (OLD.authority IS NOT NULL AND NEW.authority IS DISTINCT FROM OLD.authority)
       OR (OLD.initiated_at IS NOT NULL AND NEW.initiated_at IS DISTINCT FROM OLD.initiated_at)
       OR (OLD.provider_expires_at IS NOT NULL AND NEW.provider_expires_at IS DISTINCT FROM OLD.provider_expires_at)
       OR (OLD.redirect_until IS NOT NULL AND NEW.redirect_until IS DISTINCT FROM OLD.redirect_until)
       OR ((NEW.state <> OLD.state) AND NOT (
           (OLD.state = 'CREATED' AND NEW.state IN ('INITIATING', 'CANCELLED', 'VERIFIED'))
           OR (OLD.state = 'INITIATING' AND NEW.state IN ('AWAITING_CUSTOMER', 'UNKNOWN', 'FAILED', 'VERIFIED'))
           OR (OLD.state IN ('AWAITING_CUSTOMER', 'AWAITING_VERIFICATION', 'UNKNOWN')
               AND NEW.state IN ('AWAITING_VERIFICATION', 'UNKNOWN', 'FAILED', 'VERIFIED'))
           OR (OLD.state = 'FAILED' AND NEW.state = 'VERIFIED' AND OLD.authority IS NOT NULL)
       ))
       OR (NEW.state <> OLD.state AND NEW.revision <> OLD.revision + 1)
       OR (NEW.state = OLD.state AND NEW.revision <> OLD.revision)
       OR (NEW.redirect_until IS NOT NULL AND NEW.authority IS NULL)
    THEN
        RAISE EXCEPTION 'payment_attempt_transition_invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.payments_record_attempt() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' OR OLD.revision <> NEW.revision THEN
        INSERT INTO public.payments_paymentevent (attempt_id, state, revision, recorded_at)
        VALUES (NEW.id, NEW.state, NEW.revision, clock_timestamp());
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION public.payments_check_receipt() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE attempt public.payments_paymentattempt%ROWTYPE;
DECLARE principal bigint;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW) - ARRAY['next_apply_at', 'apply_attempts'])
            IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['next_apply_at', 'apply_attempts']) THEN
            RAISE EXCEPTION 'Payment receipt terms are immutable' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO STRICT attempt FROM public.payments_paymentattempt WHERE id = NEW.attempt_id;
    SELECT amount_tomans INTO STRICT principal FROM public.payments_paymentintent WHERE id = attempt.intent_id;
    IF NEW.principal_tomans <> principal OR NEW.merchant_namespace <> attempt.merchant_namespace
       OR (attempt.method = 'GATEWAY' AND (attempt.authority IS NULL
           OR NEW.external_reference IS NULL OR NEW.external_reference !~ '^[A-Za-z0-9_-]{1,128}$'))
       OR (attempt.method = 'WALLET' AND (NEW.external_reference IS NOT NULL OR NEW.fee_gateway_units IS NOT NULL))
    THEN
        RAISE EXCEPTION 'payment_receipt_source_invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION public.payments_check_verification() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF EXISTS (
        SELECT FROM public.payments_paymentattempt a WHERE a.id = NEW.id
        AND ((a.state = 'VERIFIED') <> EXISTS (
            SELECT FROM public.payments_paymentreceipt r WHERE r.attempt_id = a.id
        ))
    ) THEN
        RAISE EXCEPTION 'Payment verification requires its authoritative receipt' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION public.payments_finish_verification(p_attempt uuid, p_method text, p_profile text,
    p_authority text, p_amount bigint, p_unit text, p_reference text, p_fee bigint) RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE attempt public.payments_paymentattempt%ROWTYPE;
DECLARE result public.payments_paymentreceipt%ROWTYPE;
DECLARE principal bigint;
DECLARE stamp timestamptz;
BEGIN
    SELECT * INTO STRICT attempt FROM public.payments_paymentattempt WHERE id = p_attempt FOR UPDATE;
    IF attempt.method <> p_method OR attempt.profile IS DISTINCT FROM p_profile
       OR attempt.authority IS DISTINCT FROM p_authority
       OR attempt.gateway_amount IS DISTINCT FROM p_amount OR attempt.gateway_unit IS DISTINCT FROM p_unit
       OR (attempt.synthetic AND current_database() <> 'serviceflow_test_payments')
       OR (p_method = 'GATEWAY' AND attempt.state NOT IN
          ('INITIATING', 'AWAITING_CUSTOMER', 'AWAITING_VERIFICATION', 'UNKNOWN', 'FAILED', 'VERIFIED'))
       OR (p_method = 'WALLET' AND attempt.state NOT IN ('CREATED', 'VERIFIED'))
    THEN
        RAISE EXCEPTION 'payment_receipt_source_invalid' USING ERRCODE = '23514';
    END IF;
    SELECT * INTO result FROM public.payments_paymentreceipt WHERE attempt_id = attempt.id;
    IF FOUND THEN
        IF result.external_reference IS DISTINCT FROM p_reference THEN
            RAISE EXCEPTION 'payment_receipt_reference_conflict' USING ERRCODE = '23514';
        END IF;
        RETURN result.id;
    END IF;
    SELECT amount_tomans INTO STRICT principal FROM public.payments_paymentintent WHERE id = attempt.intent_id;
    stamp := clock_timestamp();
    INSERT INTO public.payments_paymentreceipt
        (id, attempt_id, principal_tomans, merchant_namespace, external_reference, fee_gateway_units,
         verified_at, next_apply_at, apply_attempts)
    VALUES (gen_random_uuid(), attempt.id, principal, attempt.merchant_namespace, p_reference, p_fee,
            stamp, stamp, 0)
    RETURNING * INTO result;
    UPDATE public.payments_paymentattempt SET state = 'VERIFIED', revision = revision + 1,
        claim = NULL, claimed_until = NULL WHERE id = attempt.id;
    RETURN result.id;
END $$;

CREATE FUNCTION public.payments_issue_external(p_attempt uuid, p_profile text, p_authority text,
    p_amount bigint, p_unit text, p_reference text, p_fee bigint) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT public.payments_finish_verification(p_attempt, 'GATEWAY', p_profile, p_authority,
        p_amount, p_unit, p_reference, p_fee)
$$;

CREATE FUNCTION public.payments_issue_local(p_attempt uuid) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT public.payments_finish_verification(p_attempt, 'WALLET', '', NULL, NULL, '', NULL, NULL)
$$;

CREATE TRIGGER payment_intent_scope BEFORE INSERT ON public.payments_paymentintent
    FOR EACH ROW EXECUTE FUNCTION public.payments_check_intent();
CREATE TRIGGER payment_attempt_integrity BEFORE INSERT OR UPDATE ON public.payments_paymentattempt
    FOR EACH ROW EXECUTE FUNCTION public.payments_check_attempt();
CREATE TRIGGER payment_attempt_history AFTER INSERT OR UPDATE ON public.payments_paymentattempt
    FOR EACH ROW EXECUTE FUNCTION public.payments_record_attempt();
CREATE TRIGGER payment_receipt_integrity BEFORE INSERT OR UPDATE ON public.payments_paymentreceipt
    FOR EACH ROW EXECUTE FUNCTION public.payments_check_receipt();
CREATE CONSTRAINT TRIGGER payment_verification_integrity AFTER INSERT OR UPDATE ON public.payments_paymentattempt
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.payments_check_verification();
REVOKE EXECUTE ON FUNCTION public.payments_check_intent(), public.payments_check_attempt(),
    public.payments_check_receipt(), public.payments_record_attempt(), public.payments_check_verification(),
    public.payments_reject_history_change(),
    public.payments_finish_verification(uuid, text, text, text, bigint, text, text, bigint),
    public.payments_issue_external(uuid, text, text, bigint, text, text, bigint),
    public.payments_issue_local(uuid) FROM PUBLIC;
