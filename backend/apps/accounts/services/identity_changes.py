from dataclasses import replace
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.contracts import NoticeMessageContext
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.rendering import EmailTemplate
from apps.notifications.services import enqueue_notification

from ..models import ChallengePurpose, ProofPurpose, User
from ..security.recovery import fence_epoch, security_repository
from ..security.redemption import InvalidOtp, advance_phone_revision
from ..security.repository import ResendUnavailable
from .authentication import advance_security, audit, lock_actor, refresh_session
from .challenges import (
    audited_actor,
    context_for,
    issue_permit,
    lock_emails,
    milliseconds,
    phone_snapshot,
    queue,
    receipt,
    use_code,
)
from .errors import AccountError
from .reauthentication import consume_proof
from .registration import eligible, release_reservation


def _notice(email):
    if email:
        enqueue_notification(
            channel="email",
            template=EmailTemplate.SECURITY_NOTICE,
            locale="en",
            recipient=email,
            context=NoticeMessageContext(),
            expires_at=timezone.now() + timedelta(minutes=55),
        )


@sensitive_variables()
def change_contact(
    request, purpose, contact, *, proof=None, challenge_id=None, code=None, locale="en"
):
    phone = purpose == ChallengePurpose.CHANGE_PHONE
    field = "phone_number" if phone else "email"
    proof_purpose = ProofPurpose.CHANGE_PHONE if phone else ProofPurpose.CHANGE_EMAIL
    actor = request.user
    expected = context_for(request, purpose, contact)
    if code is None:
        permit = issue_permit(request, expected)
        try:
            with transaction.atomic(durable=True):
                fence_epoch(permit.epoch)
                revision = phone_snapshot(contact) if phone else None
                user = lock_actor(actor)
                context = replace(
                    expected,
                    user_id=user.pk,
                    security_version=user.security_version,
                    phone_revision=revision,
                    locale=locale,
                    resend_deadline_ms=milliseconds(timezone.now() + timedelta(minutes=10)),
                )
                if challenge_id:
                    stored = security_repository().challenge_context(permit.epoch, challenge_id)
                    if (
                        not stored
                        or replace(
                            stored[0], resend_deadline_ms=context.resend_deadline_ms, locale=locale
                        )
                        != context
                    ):
                        raise InvalidOtp()
                    context = stored[0]
                else:
                    consume_proof(request, user, proof_purpose, proof)
                queued = queue(
                    permit,
                    context,
                    contact,
                    locale,
                    resend=challenge_id,
                    first_phone=phone and not user.has_verified_phone,
                )
        except InvalidOtp, ResendUnavailable:
            raise AccountError("invalid_challenge") from None
        return receipt(queued)

    old = getattr(actor, field)

    def operation(context, phone_locks):
        if not phone:
            lock_emails(old, contact)
        target = User.objects.filter(**{field: contact}).values_list("pk", flat=True).first()
        locked = {
            user.pk: user
            for user in User.objects.select_for_update()
            .filter(pk__in={actor.pk, target})
            .order_by("pk")
        }
        current = audited_actor(context, locked.get(actor.pk))
        other = locked.get(target)
        if getattr(current, field) != old:
            raise InvalidOtp()
        if contact == old and (current.has_verified_phone if phone else current.has_verified_email):
            raise AccountError("identity_conflict", 409)
        if other and other.pk != current.pk:
            if (
                phone
                or not eligible(other)
                or not other.email_confirmation_expires_at
                or other.email_confirmation_expires_at > timezone.now()
            ):
                raise AccountError("identity_conflict", 409)
            release_reservation(other)
        previous_email = current.email if current.has_verified_email else None
        setattr(current, field, contact)
        try:
            with transaction.atomic():
                if phone:
                    current.phone_verified_at = timezone.now()
                    advance_security(current, ("phone_number", "phone_verified_at"))
                    for index in phone_locks.values():
                        advance_phone_revision(index)
                else:
                    current.email_verified_at = timezone.now()
                    current.email_confirmation_expires_at = None
                    advance_security(
                        current, ("email", "email_verified_at", "email_confirmation_expires_at")
                    )
        except IntegrityError as error:
            constraint = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
            if constraint in ("accounts_user_phone_uniq", "accounts_user_email_ci_uniq"):
                raise AccountError("identity_conflict", 409) from None
            raise
        try:
            _notice(previous_email)
        except ProviderUnavailable, DeliveryKeyUnavailable:
            audit(current, "security_notice_unavailable", purpose)
        audit(current, "identity_changed", purpose)
        return current.pk, current

    user = use_code(
        request,
        expected,
        challenge_id,
        code,
        operation,
        phone=contact if phone else None,
        other_phones=(old,) if phone and old else (),
        actor_id=actor.pk,
        actor_version=actor.security_version,
    )
    refresh_session(request, user)
    return user
