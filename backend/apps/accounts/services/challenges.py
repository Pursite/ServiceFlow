import hmac
from datetime import timedelta
from math import ceil
from uuid import uuid4

from django.conf import settings
from django.db import connection
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ..models import ChallengePurpose, RecoveryPurpose, User
from ..security.delivery_guard import channel_for_context, destination_digest
from ..security.redemption import InvalidOtp, lock_phone_ownership, phone_revision, redeem
from ..security.repository import Operation, OtpContext, SecurityUnavailable, otp_digest
from .authentication import admission, ownership_lock_id, session_binding
from .otp_delivery import enqueue_authorized_otp


def milliseconds(when):
    return int(when.timestamp() * 1000)


def context_for(request, purpose, contact, flow_id="", **kwargs):
    channel = channel_for_context(OtpContext(purpose, "0" * 64, "0" * 64))
    return OtpContext(
        purpose, destination_digest(channel, contact), session_binding(request, flow_id), **kwargs
    )


def issue_permit(request, context):
    return admission(
        request, Operation.ISSUE, context.scope, context.destination_digest, context.purpose
    )[1]


def lock_emails(*emails):
    with connection.cursor() as cursor:
        for lock_id in sorted({ownership_lock_id(email) for email in emails if email}):
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_id])


def phone_snapshot(phone):
    index = lock_phone_ownership(phone)[phone]
    return phone_revision(index)


def user_for_contact(field, contact):
    return User.objects.select_for_update().filter(**{field: contact}).first()


def queue(permit, context, contact, locale, *, resend=None, first_phone=False):
    deadline = context.resend_deadline_ms
    if deadline is not None and deadline <= milliseconds(timezone.now() + timedelta(seconds=31)):
        raise InvalidOtp()
    return enqueue_authorized_otp(
        permit=permit,
        context=context,
        recipient=contact,
        locale=context.locale or locale,
        resend_of=resend,
        first_phone=first_phone,
        proof_purpose=context.proof_purpose,
    )


def receipt(queued=None, *, flow_id=None):
    result = {
        "challenge_id": str(queued.challenge_id if queued else uuid4()),
        "expires_in": 300
        if flow_id or queued is None
        else max(0, ceil((queued.expires_at - timezone.now()).total_seconds())),
    }
    if flow_id:
        result["flow_id"] = str(flow_id)
    return result


@sensitive_variables()
def use_code(
    request,
    expected,
    challenge_id,
    code,
    operation,
    *,
    phone=None,
    other_phones=(),
    flow_valid=True,
    actor_id=None,
    actor_version=None,
):
    repository, permit = admission(
        request, Operation.VERIFY, expected.scope, expected.destination_digest
    )
    stored = repository.challenge_context(permit.epoch, challenge_id) if flow_valid else None
    if stored is None:
        raise InvalidOtp()
    context, key_id = stored
    if (
        context.scope != expected.scope
        or context.proof_purpose != expected.proof_purpose
        or (
            actor_id is not None
            and (context.user_id != actor_id or context.security_version != actor_version)
        )
    ):
        raise InvalidOtp()
    key = settings.OTP_HMAC_KEYS.get(key_id)
    if key is None:
        raise SecurityUnavailable()
    return redeem(
        repository,
        permit,
        challenge_id,
        context,
        otp_digest(key, challenge_id, context, code),
        operation,
        bound_phone=phone,
        other_phones=other_phones,
    )


def audited_actor(context, user=None):
    if user is None:
        user = User.objects.select_for_update().filter(pk=context.user_id).first()
    if (
        not user
        or user.pk != context.user_id
        or not user.is_active
        or user.is_staff
        or user.is_superuser
        or user.retired_at
        or user.security_version != context.security_version
    ):
        raise InvalidOtp()
    return user


def is_phone(purpose):
    return purpose in (
        ChallengePurpose.PHONE_LOGIN,
        ChallengePurpose.CHANGE_PHONE,
        ChallengePurpose.REAUTH_PHONE,
        RecoveryPurpose.PHONE,
    )


def correct_contact(a, b):
    return hmac.compare_digest(a, b)
