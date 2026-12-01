from django.db import migrations

SQL = """
ALTER TABLE bookings_booking ADD CONSTRAINT booking_membership_scope_fk
    FOREIGN KEY (staff_profile_id, tenant_id, provider_id)
    REFERENCES tenants_membership (id, tenant_id, user_id);
ALTER TABLE bookings_bookingitem ADD CONSTRAINT booking_item_parent_scope_fk
    FOREIGN KEY (booking_id, tenant_id, staff_profile_id)
    REFERENCES bookings_booking (id, tenant_id, staff_profile_id);
ALTER TABLE bookings_bookingitem ADD CONSTRAINT booking_item_offering_scope_fk
    FOREIGN KEY (offering_id, tenant_id, staff_profile_id, service_id)
    REFERENCES catalog_staffservice (id, tenant_id, staff_profile_id, service_id);

CREATE FUNCTION bookings_check_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'bookings_bookingitem' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'Accepted booking items are immutable'
                USING ERRCODE = '23514', CONSTRAINT = 'booking_item_immutable';
        END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - ARRAY['state', 'starts_at', 'ends_at', 'confirmed_at',
                            'terminated_at', 'verified_deposit_tomans', 'verified_receipt', 'revision'])
       IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['state', 'starts_at', 'ends_at', 'confirmed_at',
                            'terminated_at', 'verified_deposit_tomans', 'verified_receipt', 'revision'])
       OR (OLD.confirmed_at IS NOT NULL AND
           (NEW.confirmed_at, NEW.verified_receipt, NEW.verified_deposit_tomans)
           IS DISTINCT FROM (OLD.confirmed_at, OLD.verified_receipt, OLD.verified_deposit_tomans))
       OR (OLD.state IN ('EXPIRED', 'CANCELLED') AND NEW IS DISTINCT FROM OLD)
       OR (OLD.state = 'CONFIRMED' AND NEW.state NOT IN ('CONFIRMED', 'CANCELLED'))
       OR ((NEW.starts_at, NEW.ends_at) IS DISTINCT FROM (OLD.starts_at, OLD.ends_at)
           AND NOT (OLD.state = 'CONFIRMED' AND NEW.state = 'CONFIRMED'))
       OR (NEW IS DISTINCT FROM OLD AND NEW.revision <> OLD.revision + 1)
    THEN
        RAISE EXCEPTION 'Invalid booking update'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_snapshot_immutable';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER booking_snapshot_immutable BEFORE UPDATE ON bookings_booking
    FOR EACH ROW EXECUTE FUNCTION bookings_check_snapshot();
CREATE TRIGGER booking_item_immutable BEFORE UPDATE ON bookings_bookingitem
    FOR EACH ROW EXECUTE FUNCTION bookings_check_snapshot();

CREATE FUNCTION bookings_check_aggregate(target uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    b bookings_booking%ROWTYPE;
    item_count integer;
    price_sum bigint;
    visible integer;
    prep integer;
    recovery integer;
BEGIN
    SELECT * INTO b FROM bookings_booking WHERE id = target FOR UPDATE;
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
        FROM bookings_bookingitem WHERE booking_id = target
    ) AS ordered;

    IF item_count NOT BETWEEN 1 AND 5
       OR (item_count, price_sum, visible, prep, GREATEST(recovery, b.gap_minutes))
          IS DISTINCT FROM
          ((SELECT max(position)::integer FROM bookings_bookingitem WHERE booking_id = target),
            b.total_tomans, b.duration_minutes::integer, b.preparation_minutes::integer,
            b.trailing_minutes::integer)
       OR b.ends_at <> b.starts_at + make_interval(mins => b.duration_minutes)
       OR b.hold_expires_at > LEAST(b.created_at + interval '10 minutes',
                                   b.original_starts_at - make_interval(mins => b.preparation_minutes))
    THEN
        RAISE EXCEPTION 'Booking items or accepted timing do not match the booking'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_item_snapshot_consistency';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM bookings_bookingoccupancy AS o
        WHERE o.booking_id = target AND o.role = 'PROVIDER'
          AND o.user_id = b.provider_id AND o.blocking = (b.state IN ('HELD', 'CONFIRMED'))
          AND o.physical = tstzrange(b.starts_at - make_interval(mins => b.preparation_minutes),
                                    b.ends_at + make_interval(mins => b.trailing_minutes), '[)')
    ) OR NOT EXISTS (
        SELECT 1 FROM bookings_bookingoccupancy AS o
        WHERE o.booking_id = target AND o.role = 'CUSTOMER'
          AND o.user_id = b.customer_id AND o.blocking = (b.state IN ('HELD', 'CONFIRMED'))
          AND o.physical = tstzrange(b.starts_at, b.ends_at, '[)')
          AND o.separation = tstzrange(b.starts_at, b.ends_at + interval '30 minutes', '[)')
    ) THEN
        RAISE EXCEPTION 'Booking occupancy does not match the booking'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_occupancy_consistency';
    END IF;

    IF EXISTS (
        SELECT 1 FROM bookings_bookingchangerequest AS r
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

CREATE FUNCTION bookings_check_aggregate_trigger() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    old_id uuid;
    new_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'bookings_booking' THEN
        IF TG_OP <> 'INSERT' THEN old_id := OLD.id; END IF;
        IF TG_OP <> 'DELETE' THEN new_id := NEW.id; END IF;
    ELSE
        IF TG_OP <> 'INSERT' THEN old_id := OLD.booking_id; END IF;
        IF TG_OP <> 'DELETE' THEN new_id := NEW.booking_id; END IF;
    END IF;

    IF TG_TABLE_NAME = 'bookings_bookingitem' AND TG_OP = 'DELETE'
       AND EXISTS (SELECT 1 FROM bookings_booking WHERE id = old_id)
    THEN
        RAISE EXCEPTION 'Accepted booking items cannot be removed'
            USING ERRCODE = '23514', CONSTRAINT = 'booking_item_immutable';
    END IF;
    IF old_id IS NOT NULL THEN PERFORM bookings_check_aggregate(old_id); END IF;
    IF new_id IS NOT NULL AND new_id IS DISTINCT FROM old_id THEN
        PERFORM bookings_check_aggregate(new_id);
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER booking_aggregate_consistency
    AFTER INSERT OR UPDATE OR DELETE ON bookings_booking
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bookings_check_aggregate_trigger();
CREATE CONSTRAINT TRIGGER booking_item_consistency
    AFTER INSERT OR UPDATE OR DELETE ON bookings_bookingitem
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bookings_check_aggregate_trigger();
CREATE CONSTRAINT TRIGGER booking_occupancy_consistency
    AFTER INSERT OR UPDATE OR DELETE ON bookings_bookingoccupancy
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bookings_check_aggregate_trigger();
CREATE CONSTRAINT TRIGGER booking_change_consistency
    AFTER INSERT OR UPDATE OR DELETE ON bookings_bookingchangerequest
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION bookings_check_aggregate_trigger();
"""

REVERSE_SQL = """
DROP TRIGGER booking_change_consistency ON bookings_bookingchangerequest;
DROP TRIGGER booking_occupancy_consistency ON bookings_bookingoccupancy;
DROP TRIGGER booking_item_consistency ON bookings_bookingitem;
DROP TRIGGER booking_aggregate_consistency ON bookings_booking;
DROP TRIGGER booking_item_immutable ON bookings_bookingitem;
DROP TRIGGER booking_snapshot_immutable ON bookings_booking;
DROP FUNCTION bookings_check_aggregate_trigger();
DROP FUNCTION bookings_check_aggregate(uuid);
DROP FUNCTION bookings_check_snapshot();
ALTER TABLE bookings_bookingitem DROP CONSTRAINT booking_item_offering_scope_fk;
ALTER TABLE bookings_bookingitem DROP CONSTRAINT booking_item_parent_scope_fk;
ALTER TABLE bookings_booking DROP CONSTRAINT booking_membership_scope_fk;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0001_initial"),
        ("scheduling", "0001_initial"),
    ]
    operations = [migrations.RunSQL(SQL, REVERSE_SQL)]
