from django.db import migrations

SQL = """
CREATE FUNCTION public.payments_check_preview_booking() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.kind = 'confirmed'
       AND EXISTS (SELECT FROM public.bookings_booking WHERE id = NEW.booking_id
                   AND admission_mode IN ('LEGACY', 'PREVIEW'))
       AND NOT (
         current_database() IN ('serviceflow_test', 'serviceflow_test_bookings', 'serviceflow_test_wallets')
         AND current_user = current_database()
       )
    THEN
        RAISE EXCEPTION 'Preview bookings cannot be confirmed' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER payment_preview_booking_history AFTER INSERT ON public.bookings_bookingevent
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.payments_check_preview_booking();
REVOKE EXECUTE ON FUNCTION public.payments_check_preview_booking() FROM PUBLIC;
"""


class Migration(migrations.Migration):
    dependencies = [("payments", "0004_callback_signal")]
    operations = [migrations.RunSQL(SQL)]
