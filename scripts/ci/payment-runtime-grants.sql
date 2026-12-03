-- Disposable role assertions. Deploy with separately reviewed role and database names.
GRANT USAGE ON SCHEMA public TO serviceflow_payment_web, serviceflow_payment_callback,
    serviceflow_payment_verifier, serviceflow_payment_application;
GRANT SELECT ON public.payments_paymentattempt, public.payments_paymentintent,
    public.payments_paymentreceipt, public.payments_paymentapplication,
    public.wallets_fundingevidence, public.wallets_walletoperation
    TO serviceflow_payment_web, serviceflow_payment_verifier, serviceflow_payment_application;
GRANT SELECT ON public.payments_paymentattempt TO serviceflow_payment_callback;
GRANT SELECT ON public.tenants_membership TO serviceflow_payment_web;
GRANT UPDATE (role, status) ON public.tenants_membership TO serviceflow_payment_web;
GRANT EXECUTE ON FUNCTION public.payments_signal(uuid, text, text) TO serviceflow_payment_callback;
GRANT EXECUTE ON FUNCTION public.payments_issue_external(uuid, text, text, bigint, text, text, bigint)
    TO serviceflow_payment_verifier;
GRANT EXECUTE ON FUNCTION public.payments_issue_local(uuid) TO serviceflow_payment_web;
GRANT EXECUTE ON FUNCTION public.payments_stage_evidence(uuid, text)
    TO serviceflow_payment_web, serviceflow_payment_application;
GRANT EXECUTE ON FUNCTION public.wallets_return_booking_payment(uuid), public.wallets_top_up(uuid)
    TO serviceflow_payment_application;
GRANT EXECUTE ON FUNCTION public.wallets_booking_event(uuid)
    TO serviceflow_payment_application, serviceflow_payment_web;
