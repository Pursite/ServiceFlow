from dataclasses import asdict, replace
from datetime import timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.notifications.services import check_delivery_configuration

from ..models import ChallengePurpose, OtpRedemptionReceipt, RecoveryPurpose, User
from ..security.delivery_guard import channel_for_context
from ..security.recovery import fence_epoch, security_repository
from ..security.redemption import InvalidOtp, advance_phone_revision
from ..security.repository import OtpContext, ResendUnavailable, SecurityUnavailable
from .authentication import (
    FLOWS,
    _lock_session,
    advance_security,
    audit,
    establish_session,
    logout_session,
)
from .challenges import (
    audited_actor,
    context_for,
    correct_contact,
    is_phone,
    issue_permit,
    lock_emails,
    milliseconds,
    phone_snapshot,
    queue,
    receipt,
    use_code,
    user_for_contact,
)
from .errors import AccountError


@sensitive_variables()
def strong_password(password, user=None):
    try:
        if not 15 <= len(password) <= 128:
            raise ValidationError("Invalid password length.")
        validate_password(password, user)
    except ValidationError:
        raise AccountError("weak_password") from None


def release_reservation(user):
    user.email = None
    user.email_confirmation_expires_at = None
    fields = ["email", "email_confirmation_expires_at"]
    if not user.has_verified_phone:
        user.retired_at = timezone.now()
        user.is_active = False
        user.set_unusable_password()
        fields.extend(["retired_at", "is_active", "password"])
    advance_security(user, fields)


def eligible(user):
    return bool(
        user
        and user.is_active
        and not user.is_staff
        and not user.is_superuser
        and not user.retired_at
    )


def reservation(user):
    return (
        eligible(user)
        and not user.has_verified_email
        and user.email_confirmation_expires_at
        and user.email_confirmation_expires_at > timezone.now() + timedelta(seconds=31)
    )


def recovery_owner(user, purpose):
    if not eligible(user) or not user.has_usable_password():
        return False
    if purpose == RecoveryPurpose.EMAIL:
        return user.has_verified_email
    return user.has_verified_phone and not user.has_verified_email


def _flow(request, purpose, flow_id, context):
    flow = request.session.get(FLOWS, {}).get(purpose)
    if (
        flow
        and flow["id"] == str(flow_id)
        and flow["deadline"] > milliseconds(timezone.now())
        and correct_contact(flow["destination"], context.destination_digest)
    ):
        return flow
    return None


def _persist_flow(request, purpose, flow):
    previous = request.session.get(FLOWS, {}).get(purpose)
    with transaction.atomic(durable=True):
        stored, data = _lock_session(request)
        flows = data.setdefault(FLOWS, {})
        if flows.get(purpose) != previous:
            raise AccountError("session_changed", 409)
        flows[str(purpose)] = flow
        # Keep the existing cookie and expiry. Updating the loaded request
        # session would let SessionMiddleware overwrite a newer flow snapshot.
        stored.session_data = request.session.encode(data)
        stored.save(update_fields=["session_data"])


def _check_delivery(context):
    check_delivery_configuration(channel_for_context(context))
    if settings.OTP_HMAC_ACTIVE_KEY_ID not in settings.OTP_HMAC_KEYS:
        raise SecurityUnavailable()


@sensitive_variables()
def start(request, purpose, contact, *, locale="en", password=None):
    flow_id = uuid4()
    deadline = milliseconds(timezone.now() + timedelta(minutes=15))
    expected = context_for(request, purpose, contact, flow_id, resend_deadline_ms=deadline)
    permit = issue_permit(request, expected)
    _check_delivery(expected)
    confirm = purpose == ChallengePurpose.CONFIRM_EMAIL
    if confirm:
        strong_password(password, User(email=contact))
        # Do comparable password hashing for both a provisional account and a decoy.
        provisional = User(email=contact)
        provisional.set_password(password)
        previous = request.session.get(FLOWS, {}).get(purpose)
        if previous and _flow(request, purpose, previous["id"], expected):
            return previous["response"]
    with transaction.atomic(durable=True):
        fence_epoch(permit.epoch)
        if is_phone(purpose):
            revision = phone_snapshot(contact)
            owner = user_for_contact("phone_number", contact)
        else:
            lock_emails(contact)
            revision = None
            owner = user_for_contact("email", contact)
        if confirm and owner and eligible(owner) and owner.email_confirmation_expires_at:
            if owner.email_confirmation_expires_at <= timezone.now():
                release_reservation(owner)
                owner = None
        if confirm and owner is None:
            provisional.username = f"sf-{uuid4().hex}"
            provisional.email_confirmation_expires_at = timezone.now() + timedelta(hours=24)
            provisional.save(force_insert=True)
            owner = provisional
        if confirm:
            allowed = owner is provisional
        elif purpose == ChallengePurpose.RECLAIM_EMAIL:
            allowed = bool(reservation(owner))
        elif purpose == ChallengePurpose.PHONE_LOGIN:
            allowed = owner is None or (eligible(owner) and owner.has_verified_phone)
        else:
            allowed = recovery_owner(owner, purpose)
        snapshot = replace(
            expected,
            user_id=owner.pk if allowed and owner else None,
            security_version=owner.security_version if allowed and owner else None,
            phone_revision=revision,
            reservation_expires_ms=milliseconds(owner.email_confirmation_expires_at)
            if allowed
            and purpose in (ChallengePurpose.CONFIRM_EMAIL, ChallengePurpose.RECLAIM_EMAIL)
            else None,
        )
        sent = queue(permit, snapshot, contact, locale) if allowed else None
    response = receipt(sent, flow_id=flow_id)
    _persist_flow(
        request,
        purpose,
        {
            "id": str(flow_id),
            "destination": expected.destination_digest,
            "deadline": deadline,
            "context": asdict(snapshot) if allowed else None,
            "redis_challenge": str(sent.challenge_id) if sent else None,
            "response": response,
            "locale": locale,
        },
    )
    return response


def resend(request, purpose, contact, flow_id, challenge_id):
    expected = context_for(request, purpose, contact, flow_id)
    permit = issue_permit(request, expected)
    flow = _flow(request, purpose, flow_id, expected)
    if not flow or flow["response"]["challenge_id"] != str(challenge_id):
        raise AccountError("invalid_flow")
    _check_delivery(expected)
    sent = None
    snapshot = flow["context"]
    if snapshot and flow["deadline"] > milliseconds(timezone.now() + timedelta(seconds=31)):
        context = OtpContext(**snapshot)
        repository = security_repository()
        predecessor = UUID(flow.get("redis_challenge") or str(challenge_id))
        try:
            with transaction.atomic(durable=True):
                fence_epoch(permit.epoch)
                if is_phone(purpose):
                    revision = phone_snapshot(contact)
                    owner = user_for_contact("phone_number", contact)
                    if revision != context.phone_revision:
                        raise InvalidOtp()
                else:
                    lock_emails(contact)
                    owner = user_for_contact("email", contact)
                if (owner.pk if owner else None) != context.user_id:
                    raise InvalidOtp()
                if owner and (
                    not eligible(owner) or owner.security_version != context.security_version
                ):
                    raise InvalidOtp()
                if context.reservation_expires_ms and (
                    not reservation(owner)
                    or milliseconds(owner.email_confirmation_expires_at)
                    != context.reservation_expires_ms
                ):
                    raise InvalidOtp()
                previous = repository.challenge_context(permit.epoch, predecessor)
                if (
                    previous is None
                    and OtpRedemptionReceipt.objects.filter(pk=predecessor).exists()
                ):
                    raise InvalidOtp()
                sent = queue(
                    permit,
                    context,
                    contact,
                    flow["locale"],
                    resend=predecessor if previous else None,
                )
        except InvalidOtp, ResendUnavailable:
            pass  # Preserve the public resend contract for stale and decoy flows.
    response = receipt(sent, flow_id=flow_id)
    _persist_flow(
        request,
        purpose,
        {
            **flow,
            "response": response,
            "redis_challenge": str(sent.challenge_id)
            if sent
            else flow.get("redis_challenge", str(challenge_id) if snapshot else None),
        },
    )
    return response


@sensitive_variables()
def verify(request, purpose, contact, flow_id, challenge_id, code, *, new_password=None):
    expected = context_for(request, purpose, contact, flow_id)
    flow = _flow(request, purpose, flow_id, expected)
    if new_password is not None:
        strong_password(
            new_password, User(**{"phone_number" if is_phone(purpose) else "email": contact})
        )

    @sensitive_variables()
    def operation(context, phone_locks):
        if not is_phone(purpose):
            lock_emails(contact)
        if purpose == ChallengePurpose.PHONE_LOGIN and context.user_id is None:
            if user_for_contact("phone_number", contact):
                raise InvalidOtp()
            user = User.objects.create_user(phone_number=contact, phone_verified_at=timezone.now())
            advance_phone_revision(phone_locks[contact])
            audit(user, "phone_registered", purpose)
            return user.pk, user
        user = audited_actor(context)
        if purpose == ChallengePurpose.PHONE_LOGIN:
            if not user.has_verified_phone or user.phone_number != contact:
                raise InvalidOtp()
            audit(user, "phone_login", purpose)
        elif purpose in (RecoveryPurpose.EMAIL, RecoveryPurpose.PHONE):
            actual = user.email if purpose == RecoveryPurpose.EMAIL else user.phone_number
            if actual != contact or not recovery_owner(user, purpose):
                raise InvalidOtp()
            strong_password(new_password, user)
            user.set_password(new_password)
            advance_security(user, ("password",))
            audit(user, "password_recovered", purpose)
        else:
            if (
                not reservation(user)
                or user.email != contact
                or (
                    milliseconds(user.email_confirmation_expires_at)
                    != context.reservation_expires_ms
                )
            ):
                raise InvalidOtp()
            if purpose == ChallengePurpose.RECLAIM_EMAIL:
                release_reservation(user)
                user = User.objects.create_user(
                    email=contact, password=new_password, email_verified_at=timezone.now()
                )
            else:
                user.email_verified_at = timezone.now()
                user.email_confirmation_expires_at = None
                advance_security(user, ("email_verified_at", "email_confirmation_expires_at"))
            audit(user, "email_verified", purpose)
        return user.pk, user

    user = use_code(
        request,
        expected,
        challenge_id,
        code,
        operation,
        phone=contact if is_phone(purpose) else None,
        flow_valid=bool(
            flow
            and flow["context"]
            and (flow.get("redis_challenge") or flow["response"]["challenge_id"])
            == str(challenge_id)
        ),
    )
    if purpose in (RecoveryPurpose.EMAIL, RecoveryPurpose.PHONE):
        logout_session(request)
    else:
        establish_session(request, user)
    return user
