"""Protected conversion of an existing hold using authoritative receipt evidence."""

from dataclasses import dataclass
from uuid import UUID

from django.db import IntegrityError, transaction

from apps.accounts.services.authentication import public_user
from apps.tenants.services import TenantError, fail
from apps.wallets.eligibility import is_restricted
from apps.wallets.policy import deposit_amount

from . import calendar, events, occupancy, services
from .models import AdmissionMode, BookingEvent, State


@dataclass(frozen=True)
class VerifiedDeposit:
    reference: UUID
    booking_id: UUID
    amount_tomans: int
    price_unit: str
    accepted_total_tomans: int
    deposit_policy: str


def resolve_verified_deposit(reference):
    from apps.payments.services import verified_deposit

    return verified_deposit(reference)


def _existing(event, booking_id):
    if event.booking_id != booking_id:
        fail("booking_receipt_conflict")
    return event


def _process(booking_id, reference):
    with transaction.atomic():
        snapshot = services._snapshot(booking_id, None, platform=True)
        scope = services.lock_scope(
            snapshot["tenant_id"], snapshot["staff_profile_id"], snapshot["customer_id"]
        )
        rows = services._lock_bookings(scope, target=booking_id)
        booking = next(row for row in rows if row.pk == booking_id)
        if booking.admission_mode == AdmissionMode.CHECKOUT:
            # Checkout confirmations require an atomic Payments application.
            fail("booking_verification_unavailable", 503)
        return confirm_locked(scope, booking, reference, resolve_verified_deposit)


def confirm_locked(scope, booking, reference, resolver=resolve_verified_deposit):
    """Call only inside the ordered Booking and financial application transaction."""
    original = BookingEvent.objects.filter(receipt_reference=reference).first()
    if original:
        return _existing(original, booking.pk)
    receipt = resolver(reference)
    if (
        receipt.reference != reference
        or receipt.booking_id != booking.pk
        or receipt.price_unit != booking.price_unit
        or receipt.accepted_total_tomans != booking.total_tomans
        or receipt.deposit_policy != booking.deposit_policy
        or type(receipt.amount_tomans) is not int
        or not 0 < receipt.amount_tomans <= booking.total_tomans
        or (
            booking.admission_mode == AdmissionMode.CHECKOUT
            and receipt.amount_tomans != deposit_amount(booking.total_tomans)
        )
    ):
        fail("booking_receipt_conflict")
    safe = calendar.provider_safety(scope.tenant, scope.profile, scope.provider) and public_user(
        scope.customer
    )
    if booking.admission_mode == AdmissionMode.CHECKOUT and safe:
        safe = calendar.compatible(booking, active_only=True)
        if safe:
            try:
                occupancy.assert_free(
                    booking.provider_id,
                    booking.customer_id,
                    calendar.frozen_bundle(booking),
                    booking.starts_at,
                    now=services.now_db(),
                    exclude=booking.pk,
                )
            except TenantError as error:
                if error.code != "booking_time_unavailable":
                    raise
                safe = False
    now = services.now_db()
    services.expire_hold(booking, now)
    if (
        booking.state != State.HELD
        or not safe
        or now >= services.prep_start(booking)
        or is_restricted(scope.tenant.pk, now=now)
    ):
        return events.emit(booking, "confirmation_reconciliation_required", now, receipt=receipt)
    previous = booking.state, booking.starts_at
    booking.state, booking.confirmed_at = State.CONFIRMED, now
    booking.verified_deposit_tomans, booking.verified_receipt = receipt.amount_tomans, reference
    booking.revision += 1
    booking.save(
        update_fields=[
            "state",
            "confirmed_at",
            "verified_deposit_tomans",
            "verified_receipt",
            "revision",
        ]
    )
    # Both states reserve the same already-validated occupancy.
    return events.emit(
        booking,
        "confirmed",
        now,
        previous=previous,
        receipt=receipt,
        recipients=(booking.customer_id, booking.provider_id),
    )


def confirm_verified_deposit(booking_id, reference):
    """Return one durable confirmation or reconciliation disposition per verified receipt."""
    try:
        return services.retry_command(lambda: _process(booking_id, reference))
    except IntegrityError as error:
        # A concurrent command on an unrelated booking may race on the same global receipt ID.
        constraint = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
        if constraint not in {
            "bookings_bookingevent_receipt_reference_key",
            "bookings_booking_verified_receipt_key",
        }:
            raise
        event = BookingEvent.objects.filter(receipt_reference=reference).first()
        if event is None:
            raise
        return _existing(event, booking_id)
