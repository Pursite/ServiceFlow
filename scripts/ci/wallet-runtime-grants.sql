-- Applies only to the independently provisioned Wallets test runtime role.
GRANT USAGE ON SCHEMA public TO serviceflow_wallet_runtime;
GRANT SELECT ON public.wallets_fundingevidence, public.wallets_walletoperation,
    public.wallets_ledgeraccount, public.wallets_ledgerposting, public.wallets_journalentry
    TO serviceflow_wallet_runtime;
GRANT EXECUTE ON FUNCTION public.wallets_top_up(uuid), public.wallets_booking_event(uuid),
    public.wallets_release(uuid), public.wallets_settle(uuid, bigint, uuid, bigint, uuid)
    TO serviceflow_wallet_runtime;
