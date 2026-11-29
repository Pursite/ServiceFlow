from dataclasses import replace
from datetime import timedelta

from config.localization import request_locale
from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.contracts import NoticeMessageContext
from apps.notifications.crypto import DeliveryKeyUnavailable
from apps.notifications.rendering import EmailTemplate
from apps.notifications.services import check_delivery_configuration, enqueue_notification

from ..models import VERIFY_EMAIL_OWNER, ChallengePurpose, ProofPurpose, User
from ..security.recovery import fence_epoch, security_repository
from ..security.redemption import InvalidOtp, advance_phone_revision
from ..security.repository import ResendUnavailable
from .authentication import (
    _lock_session,
    advance_security,
    audit,
    authorize_action,
    lock_actor,
    refresh_session,
)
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


def _notice(email, *, locale):
    if email:
        enqueue_notification(
            channel="email",
            template=EmailTemplate.SECURITY_NOTICE,
            locale=locale,
            recipient=email,
            context=NoticeMessageContext(),
            expires_at=timezone.now() + timedelta(minutes=55),
        )


@sensitive_variables()
def change_phone(request, phone_number, *, proof=None, challenge_id=None, code=None, locale="en"):
    purpose = ChallengePurpose.CHANGE_PHONE
    contact = phone_number
    actor = request.user
    expected = context_for(request, purpose, contact)
    if code is None:
        permit = issue_permit(request, expected)
        try:
            with transaction.atomic(durable=True):
                fence_epoch(permit.epoch)
                revision = phone_snapshot(contact)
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
                    consume_proof(request, user, ProofPurpose.CHANGE_PHONE, proof)
                queued = queue(
                    permit,
                    context,
                    contact,
                    locale,
                    resend=challenge_id,
                    first_phone=not user.has_verified_phone,
                )
        except InvalidOtp, ResendUnavailable:
            raise AccountError("invalid_challenge") from None
        return receipt(queued)

    old = actor.phone_number

    def operation(context, phone_locks):
        target = User.objects.filter(phone_number=contact).values_list("pk", flat=True).first()
        current = audited_actor(context)
        if current.phone_number != old:
            raise InvalidOtp()
        if target is not None:
            raise AccountError("identity_conflict", 409)
        previous_email = current.email if current.has_verified_email else None
        current.phone_number = contact
        current.phone_verified_at = timezone.now()
        try:
            with transaction.atomic():
                advance_security(current, ("phone_number", "phone_verified_at"))
                for index in phone_locks.values():
                    advance_phone_revision(index)
        except IntegrityError as error:
            if _constraint(error) == "accounts_user_phone_uniq":
                raise AccountError("identity_conflict", 409) from None
            raise
        try:
            _notice(previous_email, locale=request_locale(request))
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
        phone=contact,
        other_phones=(old,) if old else (),
        actor_id=actor.pk,
        actor_version=actor.security_version,
    )
    refresh_session(request, user)
    return user


def _constraint(error):
    return getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)


@sensitive_variables()
def _check_current_password(request, current_password):
    user = request.user
    authorize_action(request, user.pk, sensitive=True)
    if not user.has_usable_password():
        raise AccountError("password_state_conflict", 409)
    if not check_password(current_password, user.password):
        raise AccountError("invalid_credentials")
    return user


@sensitive_variables()
def change_email(request, email, current_password):
    actor = _check_current_password(request, current_password)
    try:
        with transaction.atomic(durable=True):
            lock_emails(actor.email, email)
            user = lock_actor(actor)
            _lock_session(request)
            if user.email == email and user.has_permanent_email:
                return user
            if User.objects.filter(email=email).exclude(pk=user.pk).exists():
                raise AccountError("identity_conflict", 409)
            previous_email = user.email if user.has_verified_email else None
            user.email = email
            user.email_verified_at = None
            user.email_confirmation_expires_at = None
            advance_security(user, ("email", "email_verified_at", "email_confirmation_expires_at"))
            audit(user, "identity_changed", ChallengePurpose.CHANGE_EMAIL)
    except IntegrityError as error:
        if _constraint(error) == "accounts_user_email_ci_uniq":
            raise AccountError("identity_conflict", 409) from None
        raise

    refresh_session(request, user)
    if previous_email:
        try:
            _notice(previous_email, locale=request_locale(request))
        except ProviderUnavailable, DeliveryKeyUnavailable, DatabaseError:
            # The committed email edit is independent of notice delivery.
            pass
    return user


def _can_verify_email(user):
    return user.has_permanent_email and not user.has_verified_email and user.has_usable_password()


@sensitive_variables()
def verify_email_ownership(
    request, *, current_password=None, locale="en", challenge_id=None, code=None
):
    actor = request.user
    email = actor.email
    if not _can_verify_email(actor):
        raise AccountError("email_verification_unavailable", 409)
    expected = context_for(request, VERIFY_EMAIL_OWNER, email)
    if code is not None:

        def operation(context, _):
            lock_emails(email)
            user = audited_actor(context)
            _lock_session(request)
            if user.email != email or not _can_verify_email(user):
                raise InvalidOtp()
            user.email_verified_at = timezone.now()
            advance_security(user, ("email_verified_at",))
            audit(user, "email_verified", VERIFY_EMAIL_OWNER)
            return user.pk, user

        user = use_code(
            request,
            expected,
            challenge_id,
            code,
            operation,
            actor_id=actor.pk,
            actor_version=actor.security_version,
        )
        refresh_session(request, user)
        return user

    if challenge_id is None:
        _check_current_password(request, current_password)
    permit = issue_permit(request, expected)
    if not settings.NOTIFICATIONS_DISPATCH_ENABLED:
        raise ProviderUnavailable()
    check_delivery_configuration("email")
    try:
        with transaction.atomic(durable=True):
            fence_epoch(permit.epoch)
            lock_emails(email)
            user = lock_actor(actor)
            _lock_session(request)
            if user.email != email or not _can_verify_email(user):
                raise InvalidOtp()
            context = replace(
                expected,
                user_id=user.pk,
                security_version=user.security_version,
                locale=locale,
                resend_deadline_ms=milliseconds(timezone.now() + timedelta(minutes=10)),
            )
            if challenge_id:
                stored = security_repository().challenge_context(permit.epoch, challenge_id)
                if (
                    not stored
                    or replace(
                        stored[0], locale=locale, resend_deadline_ms=context.resend_deadline_ms
                    )
                    != context
                ):
                    raise InvalidOtp()
                context = stored[0]
            return receipt(queue(permit, context, email, locale, resend=challenge_id))
    except InvalidOtp, ResendUnavailable:
        raise AccountError("invalid_challenge") from None
