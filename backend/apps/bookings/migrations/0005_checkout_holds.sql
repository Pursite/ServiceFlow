CREATE OR REPLACE FUNCTION public.bookings_check_aggregate(target uuid) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    b public.bookings_booking%ROWTYPE;
    item_count integer;
    price_sum bigint;
    visible integer;
    prep integer;
    recovery integer;
BEGIN
    SELECT * INTO b FROM public.bookings_booking WHERE id = target FOR UPDATE;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    IF NOT (isfinite(b.created_at) AND isfinite(b.original_starts_at) AND
            isfinite(b.starts_at) AND isfinite(b.ends_at) AND isfinite(b.hold_expires_at) AND
            COALESCE(isfinite(b.terminated_at), true) AND COALESCE(isfinite(b.confirmed_at), true))
    THEN
        RAISE EXCEPTION 'Booking timestamps must be finite'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_finite_times';
    END IF;

    SELECT count(*), sum(price_tomans), sum(duration_minutes + transition),
           max(buffer_before_minutes) FILTER (WHERE position = 1),
           max(buffer_after_minutes) FILTER (WHERE position = last_position)
    INTO item_count, price_sum, visible, prep, recovery
    FROM (
        SELECT *, GREATEST(buffer_before_minutes,
                           lag(buffer_after_minutes) OVER (ORDER BY position)) *
                   CASE WHEN position = 1 THEN 0 ELSE 1 END AS transition,
                  max(position) OVER () AS last_position
        FROM public.bookings_bookingitem WHERE booking_id = target
    ) AS ordered;

    IF item_count NOT BETWEEN 1 AND 5
       OR (item_count, price_sum, visible, prep, GREATEST(recovery, b.gap_minutes))
          IS DISTINCT FROM
          ((SELECT max(position)::integer FROM public.bookings_bookingitem WHERE booking_id = target),
            b.total_tomans, b.duration_minutes::integer, b.preparation_minutes::integer,
            b.trailing_minutes::integer)
       OR b.ends_at <> b.starts_at + make_interval(mins => b.duration_minutes)
       OR b.hold_expires_at > LEAST(b.created_at + CASE b.admission_mode WHEN 'LEGACY' THEN interval '10 minutes' ELSE interval '12 minutes' END,
                                   b.original_starts_at - make_interval(mins => b.preparation_minutes))
    THEN
        RAISE EXCEPTION 'Booking items or accepted timing do not match the booking'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_item_snapshot_consistency';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM public.bookings_bookingoccupancy AS o
        WHERE o.booking_id = target AND o.role = 'PROVIDER'
          AND o.user_id = b.provider_id AND o.blocking = (b.state IN ('HELD', 'CONFIRMED'))
          AND o.physical = tstzrange(b.starts_at - make_interval(mins => b.preparation_minutes),
                                    b.ends_at + make_interval(mins => b.trailing_minutes), '[)')
    ) OR NOT EXISTS (
        SELECT 1 FROM public.bookings_bookingoccupancy AS o
        WHERE o.booking_id = target AND o.role = 'CUSTOMER'
          AND o.user_id = b.customer_id AND o.blocking = (b.state IN ('HELD', 'CONFIRMED'))
          AND o.physical = tstzrange(b.starts_at, b.ends_at, '[)')
          AND o.separation = tstzrange(b.starts_at, b.ends_at + interval '30 minutes', '[)')
    ) THEN
        RAISE EXCEPTION 'Booking occupancy does not match the booking'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_occupancy_consistency';
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.bookings_bookingchangerequest AS r
        WHERE r.booking_id = target AND (
            NOT (r.proposer_id IN (b.customer_id, b.provider_id)
                 AND r.counterparty_id IN (b.customer_id, b.provider_id))
            OR (r.state = 'PENDING' AND
                 (b.state <> 'CONFIRMED' OR b.revision <> r.base_revision
                  OR b.starts_at <> r.original_starts_at))
        )
    ) THEN
        RAISE EXCEPTION 'Booking change does not match the participants or revision'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_change_consistency';
    END IF;
END $$;

CREATE FUNCTION public.bookings_check_new_hold() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.admission_mode NOT IN ('PREVIEW', 'CHECKOUT')
       OR NEW.hold_expires_at IS DISTINCT FROM LEAST(
          NEW.created_at + interval '12 minutes',
          NEW.original_starts_at - make_interval(mins => NEW.preparation_minutes))
    THEN
        RAISE EXCEPTION 'Invalid new booking hold policy'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_new_hold_policy';
    END IF;
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION public.bookings_check_new_hold() FROM PUBLIC;
CREATE TRIGGER booking_new_hold_policy BEFORE INSERT ON public.bookings_booking
    FOR EACH ROW EXECUTE FUNCTION public.bookings_check_new_hold();
