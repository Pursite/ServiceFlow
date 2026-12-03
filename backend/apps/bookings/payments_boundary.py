"""Protected confirmation seam for a future authoritative Payments adapter."""

from dataclasses import dataclass
from uuid import UUID

from django.db import IntegrityError, transaction

from apps.accounts.services.authentication import public_user
from apps.tenants.services import fail
from apps.wallets.eligibility import is_restricted

from . import calendar, events, services
from .models import BookingEvent, State


@dataclass(frozen=True)
class VerifiedDeposit:
    reference: UUID
    booking_id: UUID
    amount_tomans: int
    price_unit: str
    accepted_total_tomans: int
    deposit_policy: str


def resolve_verified_deposit(reference):
    # Payments must provide a locked, verified receipt and its approved rounding policy.
    fail("booking_verification_unavailable", 503)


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
        original = BookingEvent.objects.filter(receipt_reference=reference).first()
        if original:
            return _existing(original, booking_id)
        receipt = resolve_verified_deposit(reference)
        if (
            receipt.reference != reference
            or receipt.booking_id != booking_id
            or receipt.price_unit != booking.price_unit
            or receipt.accepted_total_tomans != booking.total_tomans
            or receipt.deposit_policy != booking.deposit_policy
            or type(receipt.amount_tomans) is not int
            or not 0 < receipt.amount_tomans <= booking.total_tomans
        ):
            fail("booking_receipt_conflict")
        safe = calendar.provider_safety(
            scope.tenant, scope.profile, scope.provider
        ) and public_user(scope.customer)
        now = services.now_db()
        services.expire_hold(booking, now)
        if (
            booking.state != State.HELD
            or not safe
            or now >= services.prep_start(booking)
            or is_restricted(scope.tenant.pk, now=now)
        ):
            return events.emit(
                booking, "confirmation_reconciliation_required", now, receipt=receipt
            )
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
