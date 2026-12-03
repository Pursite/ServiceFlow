from django.db import migrations

SQL = """
CREATE OR REPLACE FUNCTION public.payments_signal(p_attempt uuid, p_authority text, p_signal text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE attempt public.payments_paymentattempt%ROWTYPE;
DECLARE stamp timestamptz;
BEGIN
    IF p_signal NOT IN ('OK', 'NOK') OR p_authority !~ '^[AS][0-9A-Za-z]{35}$' THEN
        RETURN NULL;
    END IF;
    SELECT * INTO attempt FROM public.payments_paymentattempt WHERE id = p_attempt
      AND provider = 'zarinpal-v4' FOR UPDATE;
    IF NOT FOUND OR (attempt.authority IS NOT NULL AND attempt.authority <> p_authority) THEN
        RETURN NULL;
    END IF;
    stamp := clock_timestamp();
    INSERT INTO public.payments_paymentcallback (attempt_id, signal, received_at)
    VALUES (attempt.id, p_signal, stamp) ON CONFLICT DO NOTHING;
    IF FOUND AND attempt.state NOT IN ('CREATED', 'VERIFIED', 'CANCELLED') THEN
        UPDATE public.payments_paymentattempt SET next_check_at = CASE WHEN attempt.state = 'FAILED' THEN stamp ELSE least(next_check_at, stamp) END
        WHERE id = attempt.id;
    END IF;
    RETURN attempt.intent_id;
END $$;
REVOKE EXECUTE ON FUNCTION public.payments_signal(uuid, text, text) FROM PUBLIC;
"""


class Migration(migrations.Migration):
    dependencies = [("payments", "0006_return_posting_scope")]
    operations = [migrations.RunSQL(SQL)]
