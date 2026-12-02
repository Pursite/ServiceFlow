CREATE FUNCTION public.wallets_has_overdue(p_tenant uuid, p_now timestamptz)
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT FROM public.wallets_compensationobligation
                   WHERE tenant_id = p_tenant AND settled_at IS NULL AND due_at <= p_now)
$$;

CREATE FUNCTION public.wallets_post_line(p_journal uuid, p_wallet uuid, p_kind text,
    p_side char, p_amount bigint) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    account_id bigint;
    difference numeric;
BEGIN
    SELECT id INTO STRICT account_id FROM public.wallets_ledgeraccount
      WHERE wallet_id IS NOT DISTINCT FROM p_wallet AND kind = p_kind;
    difference := CASE WHEN (p_side = 'D') = (p_kind IN ('CLEARING', 'RECEIVABLE'))
                       THEN p_amount::numeric ELSE -p_amount::numeric END;
    UPDATE public.wallets_ledgeraccount SET balance = balance::numeric + difference
    WHERE id = account_id AND balance::numeric + difference BETWEEN 0 AND 9000000000000000;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'wallet_funds_unavailable';
    END IF;
    INSERT INTO public.wallets_ledgerposting (journal_id, account_id, side, amount_tomans)
    VALUES (p_journal, account_id, p_side, p_amount);
END;
$$;

CREATE FUNCTION public.wallets_add_notice(p_operation uuid, p_obligation uuid, p_recipient bigint,
    p_purpose text, p_locale text, p_due timestamptz, p_expires timestamptz) RETURNS void
LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO public.wallets_walletnoticeintent
      (id, operation_id, obligation_id, recipient_id, purpose, locale, due_at, expires_at, next_attempt_at, state)
    SELECT gen_random_uuid(), p_operation, p_obligation, p_recipient, p_purpose, p_locale,
           p_due, p_expires, p_due, 'PENDING'
    WHERE p_recipient IS NOT NULL AND p_expires > p_due
    ON CONFLICT (operation_id, purpose, recipient_id) DO NOTHING
$$;

CREATE FUNCTION public.wallets_apply(p_kind text, p_source uuid, p_actor bigint, p_key uuid,
    p_revision bigint, p_correlation uuid) RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
#variable_conflict use_variable
DECLARE
    kind text := p_kind;
    event public.bookings_bookingevent%ROWTYPE;
    booking public.bookings_booking%ROWTYPE;
    evidence public.wallets_fundingevidence%ROWTYPE;
    reservation public.wallets_depositreservation%ROWTYPE;
    obligation public.wallets_compensationobligation%ROWTYPE;
    prior public.wallets_walletoperation%ROWTYPE;
    tenant_id uuid;
    owner_id bigint;
    customer_id bigint;
    booking_id uuid;
    primary_wallet uuid;
    customer_wallet uuid;
    primary_kind text;
    happened timestamptz;
    ends timestamptz;
    deadline timestamptz;
    operation uuid := gen_random_uuid();
    prior_event uuid;
    amount bigint := 0;
    extra bigint := 0;
    entitlement bigint;
    previous_net numeric;
    restricted_before boolean;
    historical_difference boolean := false;
BEGIN
    IF kind = 'TOP_UP' THEN
        SELECT * INTO evidence FROM public.wallets_fundingevidence
          WHERE reference = p_source AND purpose = 'TOP_UP';
        IF NOT FOUND THEN RAISE EXCEPTION 'wallet_funding_unavailable'; END IF;
        SELECT w.id, w.tenant_id INTO STRICT primary_wallet, tenant_id FROM public.wallets_wallet w
          WHERE w.id = evidence.wallet_id;
    ELSIF kind = 'SETTLE' THEN
        SELECT o.tenant_id, o.customer_id, o.reservation_id
          INTO tenant_id, customer_id, booking_id
          FROM public.wallets_compensationobligation o WHERE o.id = p_source;
        IF NOT FOUND THEN RAISE EXCEPTION 'not_found'; END IF;
    ELSIF kind = 'RELEASE' THEN
        booking_id := p_source;
    ELSIF kind = 'BOOKING' THEN
        SELECT * INTO event FROM public.bookings_bookingevent WHERE id = p_source;
        IF NOT FOUND THEN RAISE EXCEPTION 'not_found'; END IF;
        kind := CASE event.kind
            WHEN 'confirmed' THEN 'RESERVE'
            WHEN 'rescheduled' THEN 'RESCHEDULE'
            WHEN 'mutually_cancelled' THEN 'MUTUAL_REFUND'
            WHEN 'provider_cancelled' THEN 'PROVIDER_REFUND'
            WHEN 'recovery_cancelled' THEN 'PROVIDER_REFUND'
            WHEN 'customer_cancelled' THEN 'CUSTOMER_CANCEL'
            ELSE NULL END;
        IF kind IS NULL THEN RAISE EXCEPTION 'wallet_invalid_source'; END IF;
        booking_id := event.booking_id;
        p_actor := event.actor_id;
    ELSE
        RAISE EXCEPTION 'wallet_invalid_source';
    END IF;

    IF booking_id IS NOT NULL AND kind <> 'SETTLE' THEN
        SELECT b.tenant_id, b.customer_id INTO tenant_id, customer_id
          FROM public.bookings_booking b WHERE b.id = booking_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'not_found'; END IF;
    END IF;

    -- Booking commands already hold this tenant lock. Every other financial writer
    -- takes it before locking Booking or Wallets rows.
    IF tenant_id IS NOT NULL THEN
        PERFORM 1 FROM public.tenants_tenant t WHERE t.id = tenant_id FOR UPDATE;
        IF NOT FOUND THEN RAISE EXCEPTION 'not_found'; END IF;
        SELECT m.user_id INTO owner_id FROM public.tenants_membership m
          WHERE m.tenant_id = tenant_id AND m.role = 'OWNER' AND m.status = 'ACTIVE';
        SELECT w.id INTO STRICT primary_wallet FROM public.wallets_wallet w WHERE w.tenant_id = tenant_id;
    END IF;
    IF kind = 'SETTLE' AND (
        owner_id IS DISTINCT FROM p_actor OR p_key IS NULL OR p_revision IS NULL
        OR NOT EXISTS (SELECT FROM public.accounts_user u WHERE u.id = p_actor AND u.is_active)
    ) THEN
        RAISE EXCEPTION 'not_found';
    END IF;
    IF booking_id IS NOT NULL AND kind <> 'SETTLE' THEN
        SELECT * INTO STRICT booking FROM public.bookings_booking WHERE id = booking_id FOR UPDATE;
    END IF;
    IF customer_id IS NOT NULL THEN
        SELECT id INTO STRICT customer_wallet FROM public.wallets_wallet WHERE user_id = customer_id;
    END IF;

    PERFORM 1 FROM public.wallets_wallet WHERE id IN (primary_wallet, customer_wallet) ORDER BY id FOR UPDATE;
    PERFORM 1 FROM public.wallets_ledgeraccount locked
      WHERE locked.wallet_id IN (primary_wallet, customer_wallet)
            OR (locked.wallet_id IS NULL AND kind = 'TOP_UP')
            OR (locked.wallet_id IS NULL AND kind = 'RESERVE')
      ORDER BY id FOR UPDATE;
    happened := clock_timestamp();

    IF kind = 'SETTLE' THEN
        SELECT * INTO prior FROM public.wallets_walletoperation WHERE actor_id = p_actor AND request_key = p_key;
        IF FOUND THEN
            IF prior.kind <> kind OR prior.source <> p_source OR prior.input_revision <> p_revision THEN
                RAISE EXCEPTION 'idempotency_conflict';
            END IF;
            RETURN prior.id;
        END IF;
    ELSE
        SELECT * INTO prior FROM public.wallets_walletoperation o WHERE o.kind = kind AND o.source = p_source;
        IF FOUND THEN RETURN prior.id; END IF;
    END IF;

    IF kind = 'TOP_UP' THEN
        amount := evidence.amount_tomans;
        primary_kind := CASE WHEN tenant_id IS NULL THEN 'PERSONAL' ELSE 'TENANT_FUNDS' END;
    ELSIF kind = 'SETTLE' THEN
        SELECT * INTO STRICT obligation FROM public.wallets_compensationobligation WHERE id = p_source FOR UPDATE;
        IF obligation.revision <> p_revision THEN RAISE EXCEPTION 'stale_revision'; END IF;
        IF obligation.settled_at IS NOT NULL THEN RAISE EXCEPTION 'wallet_invalid_state'; END IF;
        amount := obligation.amount_tomans;
        restricted_before := public.wallets_has_overdue(tenant_id, happened);
    ELSIF kind = 'RESERVE' THEN
        SELECT * INTO evidence FROM public.wallets_fundingevidence e WHERE e.reference = event.receipt_reference;
        IF NOT FOUND OR evidence.purpose <> 'BOOKING' OR evidence.booking_id <> booking.id
           OR evidence.total_tomans <> booking.total_tomans OR evidence.price_unit <> booking.price_unit
           OR evidence.deposit_policy <> booking.deposit_policy
           OR evidence.amount_tomans IS DISTINCT FROM booking.verified_deposit_tomans
           OR evidence.amount_tomans IS DISTINCT FROM event.receipt_amount_tomans
           OR evidence.reference IS DISTINCT FROM booking.verified_receipt
           OR event.next_state <> 'CONFIRMED' OR event.financial_action <> 'NONE' THEN
            RAISE EXCEPTION 'wallet_funding_unavailable';
        END IF;
        IF EXISTS (SELECT FROM public.wallets_depositreservation d WHERE d.booking_id = booking.id) THEN
            RAISE EXCEPTION 'wallet_invalid_state';
        END IF;
        amount := evidence.amount_tomans;
        ends := event.next_start + make_interval(mins => booking.duration_minutes);
    ELSE
        SELECT * INTO reservation FROM public.wallets_depositreservation d WHERE d.booking_id = booking.id FOR UPDATE;
        IF NOT FOUND OR reservation.state <> 'RESERVED' THEN RAISE EXCEPTION 'wallet_invalid_state'; END IF;
        SELECT amount_tomans INTO STRICT amount FROM public.wallets_walletoperation WHERE id = reservation.origin_id;
        SELECT id INTO prior_event FROM public.bookings_bookingevent b
          WHERE b.booking_id = booking.id
            AND (kind = 'RELEASE' OR b.revision < event.revision)
            AND b.kind IN ('confirmed', 'rescheduled', 'mutually_cancelled',
                 'customer_cancelled', 'provider_cancelled', 'recovery_cancelled')
          ORDER BY b.revision DESC LIMIT 1;
        IF prior_event IS DISTINCT FROM reservation.last_event_id THEN
            RAISE EXCEPTION 'wallet_invalid_state';
        END IF;
        IF kind = 'RELEASE' THEN
            IF happened < reservation.release_at THEN RAISE EXCEPTION 'wallet_not_due'; END IF;
        ELSIF kind = 'RESCHEDULE' THEN
            IF event.next_state <> 'CONFIRMED' OR event.financial_action <> 'NONE' THEN
                RAISE EXCEPTION 'wallet_invalid_source';
            END IF;
            ends := event.next_start + make_interval(mins => booking.duration_minutes);
        ELSIF event.next_state <> 'CANCELLED' OR event.previous_state <> 'CONFIRMED'
              OR event.financial_action <> (CASE kind WHEN 'MUTUAL_REFUND' THEN 'RETURN_DEPOSIT'
                    WHEN 'PROVIDER_REFUND' THEN 'RETURN_AND_COMPENSATE' ELSE 'ALLOCATE_DEPOSIT' END) THEN
            RAISE EXCEPTION 'wallet_invalid_source';
        END IF;
        IF kind = 'PROVIDER_REFUND' THEN
            entitlement := 10 * ((booking.total_tomans * 12 + 999) / 1000);
            extra := greatest(0, entitlement - amount);
            historical_difference := amount > entitlement;
            SELECT sum(CASE a.kind WHEN 'PAYABLE' THEN -a.balance ELSE a.balance END)
              INTO previous_net FROM public.wallets_ledgeraccount a WHERE a.wallet_id = primary_wallet;
        END IF;
    END IF;

    INSERT INTO public.wallets_walletoperation
      (id, kind, wallet_id, counterparty_id, evidence_id, booking_event_id, actor_id, source,
       request_key, input_revision, amount_tomans, compensation_tomans, historical_difference,
       correlation_id, recorded_at, policy_version)
    VALUES (operation, kind, primary_wallet, customer_wallet, evidence.reference, event.id, p_actor,
            p_source, p_key, p_revision, amount, extra, historical_difference,
            coalesce(event.correlation_id, p_correlation, gen_random_uuid()), happened, 1);

    IF kind NOT IN ('RESCHEDULE', 'CUSTOMER_CANCEL') THEN
        INSERT INTO public.wallets_journalentry (operation_id) VALUES (operation);
        IF kind = 'TOP_UP' THEN
            PERFORM public.wallets_post_line(operation, NULL, 'CLEARING', 'D', amount);
            PERFORM public.wallets_post_line(operation, primary_wallet, primary_kind, 'C', amount);
        ELSIF kind = 'RESERVE' THEN
            IF evidence.method = 'WALLET' THEN
                PERFORM public.wallets_post_line(operation, customer_wallet, 'PERSONAL', 'D', amount);
            ELSE
                PERFORM public.wallets_post_line(operation, NULL, 'CLEARING', 'D', amount);
            END IF;
            PERFORM public.wallets_post_line(operation, primary_wallet, 'TENANT_RESERVED', 'C', amount);
        ELSIF kind = 'RELEASE' THEN
            PERFORM public.wallets_post_line(operation, primary_wallet, 'TENANT_RESERVED', 'D', amount);
            PERFORM public.wallets_post_line(operation, primary_wallet, 'TENANT_FUNDS', 'C', amount);
        ELSIF kind = 'SETTLE' THEN
            PERFORM public.wallets_post_line(operation, primary_wallet, 'TENANT_FUNDS', 'D', amount);
            PERFORM public.wallets_post_line(operation, customer_wallet, 'PERSONAL', 'C', amount);
            PERFORM public.wallets_post_line(operation, primary_wallet, 'PAYABLE', 'D', amount);
            PERFORM public.wallets_post_line(operation, customer_wallet, 'RECEIVABLE', 'C', amount);
        ELSE
            PERFORM public.wallets_post_line(operation, primary_wallet, 'TENANT_RESERVED', 'D', amount);
            PERFORM public.wallets_post_line(operation, customer_wallet, 'PERSONAL', 'C', amount);
            IF extra > 0 THEN
                PERFORM public.wallets_post_line(operation, customer_wallet, 'RECEIVABLE', 'D', extra);
                PERFORM public.wallets_post_line(operation, primary_wallet, 'PAYABLE', 'C', extra);
            END IF;
        END IF;
        UPDATE public.wallets_journalentry SET sealed_at = happened WHERE operation_id = operation;
    END IF;

    IF kind = 'RESERVE' THEN
        INSERT INTO public.wallets_depositreservation
          (booking_id, origin_id, last_event_id, appointment_ends_at, release_at, state)
        VALUES (booking.id, operation, event.id, ends, ends + interval '72 hours', 'RESERVED');
    ELSIF kind = 'RESCHEDULE' THEN
        UPDATE public.wallets_depositreservation
          SET last_event_id = event.id, appointment_ends_at = ends, release_at = ends + interval '72 hours'
          WHERE wallets_depositreservation.booking_id = booking.id;
    ELSIF kind = 'CUSTOMER_CANCEL' THEN
        UPDATE public.wallets_depositreservation SET last_event_id = event.id WHERE wallets_depositreservation.booking_id = booking.id;
    ELSIF kind = 'RELEASE' THEN
        UPDATE public.wallets_depositreservation SET terminal_id = operation, state = 'RELEASED'
          WHERE wallets_depositreservation.booking_id = booking.id;
    ELSIF kind IN ('MUTUAL_REFUND', 'PROVIDER_REFUND') THEN
        UPDATE public.wallets_depositreservation
          SET last_event_id = event.id, terminal_id = operation, state = 'REFUNDED' WHERE wallets_depositreservation.booking_id = booking.id;
        IF extra > 0 THEN
            deadline := event.recorded_at + interval '48 hours';
            INSERT INTO public.wallets_compensationobligation
                (id, reservation_id, tenant_id, customer_id, assessment_id, amount_tomans, assessed_at, due_at, revision)
            VALUES (gen_random_uuid(), booking.id, tenant_id, customer_id, operation, extra, event.recorded_at, deadline, 1)
            RETURNING * INTO obligation;
            PERFORM public.wallets_add_notice(operation, obligation.id, customer_id, 'CUSTOMER_ASSESSMENT',
                booking.customer_locale, happened, happened + interval '24 hours');
            PERFORM public.wallets_add_notice(operation, obligation.id, owner_id,
                CASE WHEN previous_net >= 0 AND previous_net - amount - extra < 0
                     THEN 'OWNER_NEGATIVE' ELSE 'OWNER_ASSESSMENT' END,
                CASE WHEN event.actor_id = owner_id THEN event.actor_locale ELSE 'fa' END,
                happened, happened + interval '24 hours');
            PERFORM public.wallets_add_notice(operation, obligation.id, owner_id, 'REMINDER',
                CASE WHEN event.actor_id = owner_id THEN event.actor_locale ELSE 'fa' END,
                deadline - interval '6 hours', deadline);
        ELSE
            PERFORM public.wallets_add_notice(operation, NULL, customer_id, 'REFUND', booking.customer_locale,
                happened, happened + interval '24 hours');
        END IF;
    ELSIF kind = 'SETTLE' THEN
        UPDATE public.wallets_compensationobligation SET settlement_id = operation,
            settled_at = happened, revision = revision + 1 WHERE id = obligation.id;
        SELECT b.customer_locale INTO STRICT booking.customer_locale
          FROM public.bookings_booking b WHERE b.id = booking_id;
        PERFORM public.wallets_add_notice(operation, obligation.id, customer_id, 'CREDITED',
            booking.customer_locale, happened, happened + interval '24 hours');
        IF restricted_before AND NOT public.wallets_has_overdue(tenant_id, happened) THEN
            PERFORM public.wallets_add_notice(operation, obligation.id, owner_id, 'REOPENED',
                'fa', happened, happened + interval '24 hours');
        END IF;
    END IF;
    RETURN operation;
END;
$$;

CREATE FUNCTION public.wallets_top_up(uuid) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT public.wallets_apply('TOP_UP', $1, NULL, NULL, NULL, NULL)
$$;
CREATE FUNCTION public.wallets_booking_event(uuid) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT public.wallets_apply('BOOKING', $1, NULL, NULL, NULL, NULL)
$$;
CREATE FUNCTION public.wallets_release(uuid) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT public.wallets_apply('RELEASE', $1, NULL, NULL, NULL, NULL)
$$;
CREATE FUNCTION public.wallets_settle(uuid, bigint, uuid, bigint, uuid) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT public.wallets_apply('SETTLE', $1, $2, $3, $4, $5)
$$;

REVOKE EXECUTE ON FUNCTION public.wallets_has_overdue(uuid, timestamptz),
    public.wallets_post_line(uuid, uuid, text, char, bigint),
    public.wallets_add_notice(uuid, uuid, bigint, text, text, timestamptz, timestamptz),
    public.wallets_apply(text, uuid, bigint, uuid, bigint, uuid),
    public.wallets_top_up(uuid), public.wallets_booking_event(uuid), public.wallets_release(uuid),
    public.wallets_settle(uuid, bigint, uuid, bigint, uuid) FROM PUBLIC;
