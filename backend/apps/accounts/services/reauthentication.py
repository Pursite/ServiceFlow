import hashlib
import secrets
from dataclasses import replace
from datetime import timedelta

from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ..models import PUBLIC_REAUTH_PURPOSES, ChallengePurpose, ProofPurpose, ReauthenticationProof
from ..security.recovery import fence_epoch, security_repository
from ..security.redemption import InvalidOtp
from ..security.repository import ResendUnavailable
from .authentication import audit, authorize_action, lock_actor, session_binding
from .challenges import (
    audited_actor,
    context_for,
    issue_permit,
    phone_snapshot,
    queue,
    receipt,
    use_code,
)
from .errors import AccountError


def _proof_digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@sensitive_variables()
def grant_proof(request, user, purpose, *, flow_id=""):
    token = secrets.token_urlsafe(32)
    binding = session_binding(request, flow_id)
    now = timezone.now()
    ReauthenticationProof.objects.filter(
        user=user,
        session_digest=binding,
        security_version=user.security_version,
        purpose=purpose,
        expires_at__gt=now,
        consumed_at__isnull=True,
    ).update(consumed_at=now)
    ReauthenticationProof.objects.create(
        digest=_proof_digest(token),
        user=user,
        session_digest=binding,
        security_version=user.security_version,
        purpose=purpose,
        expires_at=now + timedelta(minutes=5),
    )
    audit(user, "reauthenticated", purpose)
    return {"proof": token, "expires_in": 300}


@sensitive_variables()
def consume_proof(request, user, purpose, token, *, flow_id=""):
    now = timezone.now()
    proof = (
        ReauthenticationProof.objects.select_for_update()
        .filter(
            digest=_proof_digest(token),
            user=user,
            session_digest=session_binding(request, flow_id),
            security_version=user.security_version,
            purpose=purpose,
            consumed_at__isnull=True,
            expires_at__gt=now,
        )
        .first()
    )
    now = timezone.now()
    if proof is None or proof.expires_at <= now:
        raise AccountError("invalid_proof")
    proof.consumed_at = now
    proof.save(update_fields=["consumed_at"])


@sensitive_variables()
def reauthenticate_with_password(request, purpose, current_password):
    authorize_action(request, request.user.pk)
    if purpose != ProofPurpose.CHANGE_PHONE or not request.user.has_usable_password():
        raise AccountError("password_state_conflict", 409)
    if not check_password(current_password, request.user.password):
        raise AccountError("invalid_credentials")
    with transaction.atomic(durable=True):
        return grant_proof(request, lock_actor(request.user), purpose)


@sensitive_variables()
def phone_action(request, purpose, *, locale="en", challenge_id=None, code=None):
    user = request.user
    phone = user.phone_number
    if purpose not in PUBLIC_REAUTH_PURPOSES or not user.has_verified_phone:
        raise AccountError("reauthentication_unavailable", 409)
    expected = context_for(request, ChallengePurpose.REAUTH_PHONE, phone, proof_purpose=purpose)
    if code is not None:

        def operation(context, _):
            current = audited_actor(context)
            if current.phone_number != phone or (
                purpose == ProofPurpose.SET_PASSWORD and current.has_usable_password()
            ):
                raise InvalidOtp()
            return current.pk, grant_proof(request, current, purpose)

        return use_code(
            request,
            expected,
            challenge_id,
            code,
            operation,
            phone=phone,
            actor_id=user.pk,
            actor_version=user.security_version,
        )
    permit = issue_permit(request, expected)
    try:
        with transaction.atomic(durable=True):
            fence_epoch(permit.epoch)
            revision = phone_snapshot(phone)
            current = lock_actor(user)
            if current.phone_number != phone or (
                purpose == ProofPurpose.SET_PASSWORD and current.has_usable_password()
            ):
                raise AccountError("password_state_conflict", 409)
            context = context_for(
                request,
                ChallengePurpose.REAUTH_PHONE,
                phone,
                user_id=current.pk,
                security_version=current.security_version,
                phone_revision=revision,
                proof_purpose=purpose,
                locale=locale,
            )
            if challenge_id:
                stored = security_repository().challenge_context(permit.epoch, challenge_id)
                if not stored or replace(stored[0], locale=locale) != context:
                    raise InvalidOtp()
                context = stored[0]
            return receipt(queue(permit, context, phone, locale, resend=challenge_id))
    except InvalidOtp, ResendUnavailable:
        raise AccountError("invalid_challenge") from None
