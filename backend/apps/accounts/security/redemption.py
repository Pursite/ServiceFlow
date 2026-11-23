"""PostgreSQL fences for the operation authorized by an acknowledged Redis consume."""

import hmac

from django.conf import settings
from django.db import DatabaseError, IntegrityError, connection, transaction

from apps.accounts.models import OtpRedemptionReceipt, PhoneOwnershipRevision

from .recovery import fence_epoch
from .repository import SecurityUnavailable


class InvalidOtp(Exception):
    def __init__(self):
        super().__init__("The code is invalid or expired.")


def lock_phone_ownership(*canonical_phones):
    """Lock all destinations in stable order and return their private index keys."""
    if not connection.in_atomic_block:
        raise RuntimeError("Phone ownership needs a PostgreSQL transaction.")
    key = settings.PHONE_OWNERSHIP_HMAC_KEY
    if not key:
        raise SecurityUnavailable()
    digests = {
        phone: hmac.digest(key, f"phone-ownership-v1:{phone}".encode(), "sha256").hex()
        for phone in canonical_phones
    }
    lock_ids = {
        int.from_bytes(bytes.fromhex(digest[:16]), "big", signed=True)
        for digest in digests.values()
    }
    with connection.cursor() as cursor:
        for lock_id in sorted(lock_ids):
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_id])
    return digests


def phone_revision(locked_digest):
    return (
        PhoneOwnershipRevision.objects.filter(pk=locked_digest)
        .values_list("revision", flat=True)
        .first()
        or 0
    )


def advance_phone_revision(locked_digest):
    """Advance the revision while holding the phone lock during a claim or release."""
    entry, created = PhoneOwnershipRevision.objects.get_or_create(pk=locked_digest)
    if not created:
        entry.revision += 1
        entry.save(update_fields=["revision"])
    return entry.revision


def redeem(
    repository,
    permit,
    challenge_id,
    context,
    digest,
    apply_operation,
    *,
    bound_phone=None,
    other_phones=(),
):
    """Consume, then commit once. The caller opens or rotates sessions after this returns.

    The caller resolves the bound canonical phone from a request whose destination
    digest was checked against the OTP context. Acquire every affected phone lock
    before calling the operation, which locks and rechecks affected user rows.
    The operation returns (subject_user_id, result).
    """
    if connection.in_atomic_block:
        raise RuntimeError("OTP redemption needs an independent PostgreSQL commit.")
    if (context.phone_revision is None) != (bound_phone is None):
        raise ValueError("A phone revision requires the bound canonical phone.")
    if not repository.verify_and_consume(permit, challenge_id, context, digest):
        raise InvalidOtp()
    try:
        with transaction.atomic(durable=True):
            fence_epoch(permit.epoch)
            if repository.probe() != (permit.epoch.run_id, permit.epoch.marker):
                raise SecurityUnavailable()
            phones = (*(phone for phone in (bound_phone,) if phone is not None), *other_phones)
            phone_locks = lock_phone_ownership(*phones) if phones else {}
            if bound_phone is not None and phone_revision(phone_locks[bound_phone]) != (
                context.phone_revision
            ):
                raise InvalidOtp()
            try:
                with transaction.atomic():
                    receipt = OtpRedemptionReceipt.objects.create(
                        challenge_id=challenge_id, purpose=context.purpose
                    )
            except IntegrityError as error:
                cause = error.__cause__
                if getattr(getattr(cause, "diag", None), "constraint_name", None) == (
                    "accounts_otpredemptionreceipt_pkey"
                ):
                    raise InvalidOtp() from None
                raise
            user_id, result = apply_operation(context, phone_locks)
            if user_id is not None:
                receipt.user_id = user_id
                receipt.save(update_fields=["user"])
        return result
    except DatabaseError:
        # Includes an ambiguous commit. The caller must never establish a session.
        raise SecurityUnavailable() from None
