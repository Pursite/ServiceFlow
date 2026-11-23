"""Account-owned eligibility check for an already committed OTP delivery."""

import hmac
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.notifications.contracts import GuardDecision

from ..identity import normalize_email_address, normalize_phone_number
from ..models import EMAIL_PURPOSES, SMS_PURPOSES, ChallengePurpose, RecoveryPurpose, User
from .recovery import fence_epoch, recover_if_needed, security_repository
from .redemption import lock_phone_ownership, phone_revision
from .repository import SecurityUnavailable

MIN_DELIVERY_VALIDITY = timedelta(seconds=30)


def channel_for_context(context):
    if context.purpose in (*EMAIL_PURPOSES, RecoveryPurpose.EMAIL):
        return "email"
    if context.purpose in (*SMS_PURPOSES, RecoveryPurpose.PHONE):
        return "sms"
    raise ValueError("Unsupported OTP delivery purpose.")


def canonical_destination(channel, recipient):
    if channel == "email":
        return normalize_email_address(recipient)
    if channel == "sms":
        return normalize_phone_number(recipient)
    raise ValueError("Unsupported OTP delivery channel.")


def destination_digest(channel, canonical):
    key = settings.RATE_LIMIT_HMAC_KEY
    if not key:
        raise SecurityUnavailable()
    return hmac.digest(key, f"otp-destination-v1:{channel}:{canonical}".encode(), "sha256").hex()


def _matches_identity(context, channel, recipient, now):
    if channel == "sms":
        private_index = lock_phone_ownership(recipient)[recipient]
        if context.phone_revision is None or context.phone_revision != phone_revision(
            private_index
        ):
            return False
    user = None
    if context.user_id is not None:
        user = User.objects.select_for_update().filter(pk=context.user_id).first()
        if (
            not user
            or not user.is_active
            or user.is_staff
            or user.retired_at is not None
            or user.security_version != context.security_version
        ):
            return False

    if context.purpose in (ChallengePurpose.CONFIRM_EMAIL, ChallengePurpose.RECLAIM_EMAIL):
        expiry = user.email_confirmation_expires_at if user else None
        return (
            expiry is not None
            and expiry > now + MIN_DELIVERY_VALIDITY
            and user.email == recipient
            and not user.has_verified_email
            and int(expiry.timestamp() * 1000) == context.reservation_expires_ms
        )
    if context.purpose == ChallengePurpose.PHONE_LOGIN:
        current_owner = (
            User.objects.filter(phone_number=recipient).values_list("pk", flat=True).first()
        )
        return current_owner == context.user_id
    if context.purpose == RecoveryPurpose.EMAIL:
        return bool(
            user
            and user.has_verified_email
            and user.email == recipient
            and user.has_usable_password()
        )
    if context.purpose == RecoveryPurpose.PHONE:
        return bool(
            user
            and not user.has_verified_email
            and user.has_verified_phone
            and user.phone_number == recipient
            and user.has_usable_password()
        )
    if context.purpose == ChallengePurpose.REAUTH_PHONE:
        return (
            context.proof_purpose is not None
            and user is not None
            and user.has_verified_phone
            and user.phone_number == recipient
        )
    if context.purpose in (ChallengePurpose.CHANGE_EMAIL, ChallengePurpose.CHANGE_PHONE):
        return user is not None
    return False


def check_delivery_guard(request):
    """Never recreate or consume an OTP. Defer only when security is unavailable."""
    try:
        if request.expires_at <= timezone.now() + MIN_DELIVERY_VALIDITY:
            return GuardDecision.CANCEL
        recipient = canonical_destination(request.channel, request.recipient)
        repository = security_repository()
        epoch = recover_if_needed(repository)
        challenge = repository.challenge_context(epoch, request.guard_ref)
        if challenge is None:
            return GuardDecision.CANCEL
        context, key_id = challenge
        if channel_for_context(context) != request.channel or not hmac.compare_digest(
            destination_digest(request.channel, recipient), context.destination_digest
        ):
            return GuardDecision.CANCEL
        if key_id not in settings.OTP_HMAC_KEYS:
            return GuardDecision.DEFER
        with transaction.atomic():
            fence_epoch(epoch)
            if not _matches_identity(context, request.channel, recipient, timezone.now()):
                return GuardDecision.CANCEL
            if repository.activate_committed(
                epoch,
                request.guard_ref,
                request.delivery_id,
                context,
                minimum_seconds=int(MIN_DELIVERY_VALIDITY.total_seconds()),
            ):
                return GuardDecision.SEND
        return GuardDecision.CANCEL
    except DatabaseError, SecurityUnavailable:
        return GuardDecision.DEFER
    except ValueError, ValidationError:
        return GuardDecision.CANCEL
