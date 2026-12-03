CREATE OR REPLACE FUNCTION public.wallets_check_posting_scope()RETURNS trigger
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
    ELSIF entry.kind = 'BOOKING_RETURN' THEN
        IF account.wallet_id IS NULL AND account.kind = 'CLEARING' THEN
            expected_side := 'D';
        ELSIF account.wallet_id = entry.wallet_id AND account.kind = 'PERSONAL' THEN
            expected_side := 'C';
        END IF;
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
