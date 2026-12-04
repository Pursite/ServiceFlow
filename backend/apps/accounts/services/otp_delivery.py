"""Enqueue the delivery for an already authorized, durably admitted OTP request."""

import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.notifications.contracts import (
    DeliveryGuardRequest,
    EmailTemplate,
    OtpMessageContext,
    SMSTemplate,
)
from apps.notifications.services import enqueue_notification

from ..models import VERIFY_EMAIL_OWNER, ChallengePurpose, ProofPurpose, RecoveryPurpose
from ..security.delivery_guard import (
    canonical_destination,
    channel_for_context,
    check_delivery_guard,
    destination_digest,
)
from ..security.recovery import fence_epoch, security_repository
from ..security.redemption import InvalidOtp
from ..security.repository import (
    Operation,
    SecurityUnavailable,
    generate_otp,
    otp_digest,
    otp_fingerprint,
)


@dataclass(frozen=True)
class QueuedOtp:
    challenge_id: UUID
    delivery_id: UUID
    expires_at: datetime


def _template(purpose, first_phone, proof_purpose):
    if first_phone and purpose != ChallengePurpose.CHANGE_PHONE:
        raise ValueError("Initial phone template requires a phone attachment.")
    if purpose == ChallengePurpose.REAUTH_PHONE:
        if proof_purpose not in ProofPurpose.values:
            raise ValueError("Phone reauthentication requires a proof purpose.")
        return (
            SMSTemplate.SET_PASSWORD
            if proof_purpose == ProofPurpose.SET_PASSWORD
            else SMSTemplate.REAUTH_PHONE
        )
    if proof_purpose is not None:
        raise ValueError("Unexpected OTP proof purpose.")
    return {
        RecoveryPurpose.EMAIL: EmailTemplate.PASSWORD_RESET,
        RecoveryPurpose.PHONE: SMSTemplate.PASSWORD_RESET,
        ChallengePurpose.CONFIRM_EMAIL: EmailTemplate.CONFIRM_EMAIL,
        ChallengePurpose.RECLAIM_EMAIL: EmailTemplate.RECLAIM_EMAIL,
        VERIFY_EMAIL_OWNER: EmailTemplate.VERIFY_EMAIL_OWNER,
        ChallengePurpose.SUPPORT_ELEVATION: EmailTemplate.SUPPORT_ELEVATION,
        ChallengePurpose.PHONE_LOGIN: SMSTemplate.PHONE_LOGIN,
        ChallengePurpose.CHANGE_PHONE: SMSTemplate.VERIFY_PHONE
        if first_phone
        else SMSTemplate.CHANGE_PHONE,
    }[purpose]


def enqueue_authorized_otp(
    *,
    permit,
    context,
    recipient,
    locale,
    ttl_seconds=300,
    first_phone=False,
    proof_purpose=None,
    resend_of=None,
):
    """Use the caller's locked account transaction and an earlier committed rate permit.

    Account use cases authorize the purpose and choose the identity snapshot.
    This service does not grant reauthentication proofs or change identities.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("OTP delivery requires the caller's account transaction.")
    if permit.operation != Operation.ISSUE or permit.binding != context.scope:
        raise ValueError("OTP delivery requires a matching issuance permit.")
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 300:
        raise ValueError("Invalid OTP lifetime.")
    channel = channel_for_context(context)
    recipient = canonical_destination(channel, recipient)
    if not hmac.compare_digest(destination_digest(channel, recipient), context.destination_digest):
        raise ValueError("OTP destination does not match its admitted context.")
    if channel == "sms" and context.phone_revision is None:
        raise ValueError("SMS OTP requires a phone ownership snapshot.")

    if context.proof_purpose != proof_purpose:
        raise ValueError("OTP reauthentication purpose mismatch.")
    template = _template(context.purpose, first_phone, proof_purpose)
    fence_epoch(permit.epoch)
    repository = security_repository()
    now_ms = int(timezone.now().timestamp() * 1000)
    for deadline in (context.reservation_expires_ms, context.resend_deadline_ms):
        if deadline is not None:
            ttl_seconds = min(ttl_seconds, (deadline - now_ms) // 1000)
    if ttl_seconds <= 30:
        raise InvalidOtp()

    challenge_id, delivery_id = uuid4(), uuid4()
    key_id = settings.OTP_HMAC_ACTIVE_KEY_ID
    key = settings.OTP_HMAC_KEYS.get(key_id)
    if key is None or not settings.RATE_LIMIT_HMAC_KEY:
        raise SecurityUnavailable()
    for _ in range(5):
        code = generate_otp()
        expires_ms = repository.prepare(
            permit,
            challenge_id,
            delivery_id,
            context,
            digest=otp_digest(key, challenge_id, context, code),
            fingerprint=otp_fingerprint(settings.RATE_LIMIT_HMAC_KEY, context, code),
            key_id=key_id,
            ttl_seconds=ttl_seconds,
            resend_of=resend_of,
        )
        if expires_ms is not None:
            break
    else:
        raise SecurityUnavailable()
    expires_at = datetime.fromtimestamp(expires_ms / 1000, UTC)
    enqueue_notification(
        channel=channel,
        template=template,
        locale=locale,
        recipient=recipient,
        context=OtpMessageContext(code=code, expiration_minutes=(ttl_seconds + 59) // 60),
        expires_at=expires_at,
        correlation_id=challenge_id,
        guard_ref=challenge_id,
        delivery_id=delivery_id,
    )
    guard = DeliveryGuardRequest(
        delivery_id=delivery_id,
        guard_ref=challenge_id,
        channel=channel,
        expires_at=expires_at,
        recipient=recipient,
    )
    transaction.on_commit(lambda: check_delivery_guard(guard), robust=True)
    return QueuedOtp(challenge_id, delivery_id, expires_at)
