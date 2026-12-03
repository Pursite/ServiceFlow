from django.db import migrations

SQL = """
LOCK TABLE public.tenants_tenant, public.tenants_membership IN SHARE ROW EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        SELECT t.id FROM public.tenants_tenant t
        LEFT JOIN public.tenants_membership m
          ON m.tenant_id = t.id AND m.role = 'OWNER' AND m.status = 'ACTIVE'
        GROUP BY t.id HAVING count(m.id) <> 1
    ) THEN
        RAISE EXCEPTION 'Ownership preflight failed: expected exactly one active owner per tenant';
    END IF;
END $$;

CREATE FUNCTION public.tenants_protect_owner() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (OLD.role = 'OWNER' AND (OLD.id, OLD.tenant_id, OLD.user_id, OLD.role, OLD.status)
            IS DISTINCT FROM (NEW.id, NEW.tenant_id, NEW.user_id, NEW.role, NEW.status))
           OR (OLD.role <> 'OWNER' AND NEW.role = 'OWNER') THEN
            RAISE EXCEPTION 'Tenant ownership is permanent'
                USING ERRCODE = '23514', CONSTRAINT = 'tenant_owner_immutable';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.role = 'OWNER' THEN
        RAISE EXCEPTION 'Tenant ownership is permanent'
            USING ERRCODE = '23514', CONSTRAINT = 'tenant_owner_immutable';
    END IF;
    RETURN OLD;
END $$;

CREATE FUNCTION public.tenants_check_owner() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM public.tenants_membership m
                   WHERE m.tenant_id = NEW.id AND m.role = 'OWNER' AND m.status = 'ACTIVE') THEN
        RAISE EXCEPTION 'An established tenant must have exactly one owner'
            USING ERRCODE = '23514', CONSTRAINT = 'tenant_owner_required';
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION public.tenants_protect_business() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.id = OLD.id THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Established businesses and ownership must be preserved'
        USING ERRCODE = '23514', CONSTRAINT = 'tenant_identity_immutable';
END $$;

REVOKE EXECUTE ON FUNCTION public.tenants_protect_owner(), public.tenants_check_owner(),
    public.tenants_protect_business() FROM PUBLIC;

CREATE TRIGGER tenant_owner_immutable BEFORE UPDATE OR DELETE ON public.tenants_membership
    FOR EACH ROW EXECUTE FUNCTION public.tenants_protect_owner();
CREATE CONSTRAINT TRIGGER tenant_owner_required AFTER INSERT ON public.tenants_tenant
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tenants_check_owner();
CREATE TRIGGER tenant_identity_immutable BEFORE UPDATE OF id OR DELETE ON public.tenants_tenant
    FOR EACH ROW EXECUTE FUNCTION public.tenants_protect_business();
CREATE TRIGGER tenant_prevent_truncate BEFORE TRUNCATE ON public.tenants_tenant
    FOR EACH STATEMENT EXECUTE FUNCTION public.tenants_protect_business();
CREATE TRIGGER tenant_membership_prevent_truncate BEFORE TRUNCATE ON public.tenants_membership
    FOR EACH STATEMENT EXECUTE FUNCTION public.tenants_protect_business();
"""


class Migration(migrations.Migration):
    dependencies = [("tenants", "0010_payout_integrity")]
    operations = [migrations.RunSQL(SQL)]
