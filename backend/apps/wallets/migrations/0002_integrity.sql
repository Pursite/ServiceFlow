ALTER TABLE public.wallets_wallet
    ADD CONSTRAINT wallet_user_fk FOREIGN KEY (user_id) REFERENCES public.accounts_user(id) ON DELETE CASCADE,
    ADD CONSTRAINT wallet_tenant_fk FOREIGN KEY (tenant_id) REFERENCES public.tenants_tenant(id) ON DELETE CASCADE;
ALTER TABLE public.wallets_ledgeraccount
    ADD CONSTRAINT wallet_account_fk FOREIGN KEY (wallet_id) REFERENCES public.wallets_wallet(id) ON DELETE CASCADE;

CREATE FUNCTION public.wallets_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'wallet_history_immutable' USING ERRCODE = '23514';
END;
$$;

CREATE FUNCTION public.wallets_provision(p_user bigint, p_tenant uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    wallet_id uuid;
BEGIN
    IF (p_user IS NULL) = (p_tenant IS NULL) THEN
        RAISE EXCEPTION 'wallet_owner_invalid' USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.wallets_wallet (id, user_id, tenant_id)
    VALUES (gen_random_uuid(), p_user, p_tenant)
    ON CONFLICT DO NOTHING;
    IF p_user IS NOT NULL THEN
        SELECT id INTO STRICT wallet_id FROM public.wallets_wallet WHERE user_id = p_user;
        INSERT INTO public.wallets_ledgeraccount (wallet_id, kind, balance)
        VALUES (wallet_id, 'PERSONAL', 0), (wallet_id, 'RECEIVABLE', 0)
        ON CONFLICT DO NOTHING;
    ELSE
        SELECT id INTO STRICT wallet_id FROM public.wallets_wallet WHERE tenant_id = p_tenant;
        INSERT INTO public.wallets_ledgeraccount (wallet_id, kind, balance)
        VALUES (wallet_id, 'TENANT_FUNDS', 0), (wallet_id, 'TENANT_RESERVED', 0), (wallet_id, 'PAYABLE', 0)
        ON CONFLICT DO NOTHING;
    END IF;
END;
$$;

CREATE FUNCTION public.wallets_after_owner_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF TG_RELID = 'public.accounts_user'::regclass THEN
        PERFORM public.wallets_provision(NEW.id, NULL);
    ELSIF TG_RELID = 'public.tenants_tenant'::regclass THEN
        PERFORM public.wallets_provision(NULL, NEW.id);
    ELSE
        RAISE EXCEPTION 'wallet_owner_invalid';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.wallets_protect_owner() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (OLD.user_id IS NOT NULL
            AND EXISTS (SELECT FROM public.accounts_user WHERE id = OLD.user_id)
            AND NOT EXISTS (SELECT FROM public.wallets_wallet WHERE user_id = OLD.user_id))
       OR (OLD.tenant_id IS NOT NULL
            AND EXISTS (SELECT FROM public.tenants_tenant WHERE id = OLD.tenant_id)
            AND NOT EXISTS (SELECT FROM public.wallets_wallet WHERE tenant_id = OLD.tenant_id)) THEN
        RAISE EXCEPTION 'wallet_owner_requires_wallet' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.wallets_account_kind() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    owner public.wallets_wallet%ROWTYPE;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (OLD.id, OLD.wallet_id, OLD.kind) IS DISTINCT FROM (NEW.id, NEW.wallet_id, NEW.kind) THEN
            RAISE EXCEPTION 'wallet_account_immutable' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.balance <> 0 THEN
            RAISE EXCEPTION 'wallet_accounts_start_empty' USING ERRCODE = '23514';
        END IF;
        IF NEW.wallet_id IS NOT NULL THEN
            SELECT * INTO STRICT owner FROM public.wallets_wallet WHERE id = NEW.wallet_id;
            IF (owner.user_id IS NOT NULL AND NEW.kind NOT IN ('PERSONAL', 'RECEIVABLE'))
               OR (owner.tenant_id IS NOT NULL AND NEW.kind NOT IN ('TENANT_FUNDS', 'TENANT_RESERVED', 'PAYABLE')) THEN
                RAISE EXCEPTION 'wallet_account_kind_invalid' USING ERRCODE = '23514';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.wallets_account_preservation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.balance <> 0 OR OLD.wallet_id IS NULL
       OR (EXISTS (SELECT FROM public.wallets_wallet WHERE id = OLD.wallet_id)
           AND NOT EXISTS (SELECT FROM public.wallets_ledgeraccount WHERE wallet_id = OLD.wallet_id AND kind = OLD.kind)) THEN
        RAISE EXCEPTION 'wallet_account_required' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.wallets_protect_posting() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    PERFORM 1 FROM public.wallets_journalentry
        WHERE operation_id = NEW.journal_id AND sealed_at IS NULL FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'wallet_journal_sealed' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.wallets_seal_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.operation_id <> NEW.operation_id OR OLD.sealed_at IS NOT NULL OR NEW.sealed_at IS NULL THEN
        RAISE EXCEPTION 'wallet_journal_immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.wallets_check_journal() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    n bigint;
    debit numeric;
    credit numeric;
    expected numeric;
    expected_count integer;
BEGIN
    SELECT count(*),
           coalesce(sum(amount_tomans) FILTER (WHERE side = 'D'), 0),
           coalesce(sum(amount_tomans) FILTER (WHERE side = 'C'), 0)
      INTO n, debit, credit
      FROM public.wallets_ledgerposting WHERE journal_id = NEW.operation_id;
    SELECT
        CASE kind WHEN 'SETTLE' THEN amount_tomans::numeric * 2
             ELSE amount_tomans::numeric + compensation_tomans END,
        CASE WHEN kind = 'SETTLE' OR compensation_tomans > 0 THEN 4 ELSE 2 END
      INTO STRICT expected, expected_count
      FROM public.wallets_walletoperation WHERE id = NEW.operation_id;
    IF NOT EXISTS (SELECT FROM public.wallets_journalentry WHERE operation_id = NEW.operation_id AND sealed_at IS NOT NULL)
       OR n <> expected_count OR debit <= 0 OR debit <> credit OR debit <> expected THEN
        RAISE EXCEPTION 'wallet_journal_unbalanced' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION public.wallets_require_journal() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.kind IN ('RESCHEDULE', 'CUSTOMER_CANCEL'))
       = EXISTS (SELECT FROM public.wallets_journalentry WHERE operation_id = NEW.id) THEN
        RAISE EXCEPTION 'wallet_journal_operation_mismatch' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER wallets_owner_user_insert AFTER INSERT ON public.accounts_user
    FOR EACH ROW EXECUTE FUNCTION public.wallets_after_owner_insert();
CREATE TRIGGER wallets_owner_tenant_insert AFTER INSERT ON public.tenants_tenant
    FOR EACH ROW EXECUTE FUNCTION public.wallets_after_owner_insert();
CREATE TRIGGER wallets_owner_immutable BEFORE UPDATE ON public.wallets_wallet
    FOR EACH ROW EXECUTE FUNCTION public.wallets_append_only();
CREATE CONSTRAINT TRIGGER wallets_owner_required AFTER DELETE ON public.wallets_wallet
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_protect_owner();
CREATE TRIGGER wallets_account_kind_check BEFORE INSERT OR UPDATE ON public.wallets_ledgeraccount
    FOR EACH ROW EXECUTE FUNCTION public.wallets_account_kind();
CREATE CONSTRAINT TRIGGER wallets_account_required AFTER DELETE ON public.wallets_ledgeraccount
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_account_preservation();
CREATE TRIGGER wallets_posting_insertion BEFORE INSERT ON public.wallets_ledgerposting
    FOR EACH ROW EXECUTE FUNCTION public.wallets_protect_posting();
CREATE TRIGGER wallets_journal_seal BEFORE UPDATE ON public.wallets_journalentry
    FOR EACH ROW EXECUTE FUNCTION public.wallets_seal_only();
CREATE CONSTRAINT TRIGGER wallets_check_journal AFTER INSERT ON public.wallets_journalentry
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_check_journal();
CREATE CONSTRAINT TRIGGER wallets_require_journal AFTER INSERT ON public.wallets_walletoperation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.wallets_require_journal();

DO $$
DECLARE
    name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['fundingevidence', 'walletoperation', 'ledgerposting'] LOOP
        EXECUTE format('CREATE TRIGGER wallets_no_change BEFORE UPDATE OR DELETE ON public.wallets_%s FOR EACH ROW EXECUTE FUNCTION public.wallets_append_only()', name);
    END LOOP;
    FOREACH name IN ARRAY ARRAY['journalentry', 'depositreservation', 'compensationobligation', 'walletnoticeintent'] LOOP
        EXECUTE format('CREATE TRIGGER wallets_no_delete BEFORE DELETE ON public.wallets_%s FOR EACH ROW EXECUTE FUNCTION public.wallets_append_only()', name);
    END LOOP;
    FOREACH name IN ARRAY ARRAY['wallet', 'ledgeraccount', 'fundingevidence', 'walletoperation',
            'journalentry', 'ledgerposting', 'depositreservation', 'compensationobligation', 'walletnoticeintent'] LOOP
        EXECUTE format('CREATE TRIGGER wallets_no_truncate BEFORE TRUNCATE ON public.wallets_%s FOR EACH STATEMENT EXECUTE FUNCTION public.wallets_append_only()', name);
    END LOOP;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.wallets_append_only(), public.wallets_provision(bigint, uuid),
    public.wallets_after_owner_insert(), public.wallets_protect_owner(), public.wallets_account_kind(),
    public.wallets_account_preservation(), public.wallets_protect_posting(), public.wallets_seal_only(),
    public.wallets_check_journal(), public.wallets_require_journal() FROM PUBLIC;

INSERT INTO public.wallets_ledgeraccount (wallet_id, kind, balance) VALUES (NULL, 'CLEARING', 0);
SELECT public.wallets_provision(id, NULL) FROM public.accounts_user ORDER BY id;
SELECT public.wallets_provision(NULL, id) FROM public.tenants_tenant ORDER BY id;
