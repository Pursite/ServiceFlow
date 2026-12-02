from django.db import migrations

SQL = """
ALTER TABLE public.tenants_tenantpayoutaccount
    ADD CONSTRAINT tenant_payout_membership_fk FOREIGN KEY (membership_id, tenant_id, owner_id)
        REFERENCES public.tenants_membership (id, tenant_id, user_id),
    ADD CONSTRAINT tenant_payout_envelope_ck CHECK (octet_length(nonce) = 12 AND octet_length(ciphertext) = 42);

CREATE FUNCTION public.tenants_payout_protect_history() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'tenant_payout_audit_immutable' USING ERRCODE = '23514';
END;
$$;
REVOKE EXECUTE ON FUNCTION public.tenants_payout_protect_history() FROM PUBLIC;
CREATE TRIGGER tenant_payout_audit_no_change BEFORE UPDATE OR DELETE
    ON public.tenants_tenantpayoutreviewaudit FOR EACH ROW
    EXECUTE FUNCTION public.tenants_payout_protect_history();
CREATE TRIGGER tenant_payout_audit_no_truncate BEFORE TRUNCATE
    ON public.tenants_tenantpayoutreviewaudit FOR EACH STATEMENT
    EXECUTE FUNCTION public.tenants_payout_protect_history();
CREATE TRIGGER tenant_payout_no_delete BEFORE DELETE
    ON public.tenants_tenantpayoutaccount FOR EACH ROW
    EXECUTE FUNCTION public.tenants_payout_protect_history();
CREATE TRIGGER tenant_payout_no_truncate BEFORE TRUNCATE
    ON public.tenants_tenantpayoutaccount FOR EACH STATEMENT
    EXECUTE FUNCTION public.tenants_payout_protect_history();

CREATE FUNCTION public.tenants_payout_require_audit() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.status IN ('VERIFIED', 'REJECTED') AND NOT EXISTS (
        SELECT FROM public.tenants_tenantpayoutreviewaudit a
        WHERE a.account_id = NEW.tenant_id AND a.submission_revision = NEW.submission_revision
          AND a.reviewer_id = NEW.reviewer_id AND a.recorded_at = NEW.reviewed_at
          AND a.decision = NEW.status AND a.reason = NEW.decision_reason
    ) THEN
        RAISE EXCEPTION 'tenant_payout_audit_required' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE EXECUTE ON FUNCTION public.tenants_payout_require_audit() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER tenant_payout_require_review_audit
    AFTER INSERT OR UPDATE ON public.tenants_tenantpayoutaccount
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION public.tenants_payout_require_audit();
"""


class Migration(migrations.Migration):
    dependencies = [("tenants", "0009_tenantpayoutaccount_tenantpayoutreviewaudit_and_more")]
    operations = [migrations.RunSQL(SQL)]
