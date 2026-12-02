from django.conf import settings
from django.db import transaction
from django.utils.translation import get_language
from django.views.decorators.debug import sensitive_variables

from apps.notifications.contracts import (
    DeliveryKeyUnavailable,
    EmailTemplate,
    ProviderUnavailable,
    SMSTemplate,
)
from apps.notifications.services import check_delivery_configuration

from ..models import RecoveryPurpose, User
from .authentication import (
    FLOWS,
    _lock_session,
    advance_security,
    audit,
    authorize_action,
    logout_session,
)
from .challenges import context_for, lock_emails, phone_snapshot
from .errors import AccountError
from .reauthentication import consume_proof
from .registration import RECOVERY_PROOFS, _flow, strong_password

RECOVERY_CHANNELS = {"email": RecoveryPurpose.EMAIL, "sms": RecoveryPurpose.PHONE}


def check_recovery_delivery(channel, recipient=None):
    if (
        not settings.NOTIFICATIONS_DISPATCH_ENABLED
        or not settings.ACCOUNTS_REDIS_SECURITY_ENABLED
        or (channel == "sms" and not settings.ACCOUNTS_PHONE_RECOVERY_ENABLED)
    ):
        raise ProviderUnavailable()
    check_delivery_configuration(
        channel,
        recipient=recipient,
        region="IR" if channel == "sms" else None,
        template=SMSTemplate.PASSWORD_RESET if channel == "sms" else EmailTemplate.PASSWORD_RESET,
        locale="fa" if get_language() == "fa" else "en",
    )


def options():
    available = {}
    for channel, name in (("email", "email_available"), ("sms", "phone_available")):
        try:
            check_recovery_delivery(channel)
        except ProviderUnavailable, DeliveryKeyUnavailable:
            available[name] = False
        else:
            available[name] = settings.OTP_HMAC_ACTIVE_KEY_ID in settings.OTP_HMAC_KEYS
    return available


@sensitive_variables()
def complete(request, channel, flow_id, proof, new_password):
    purpose = RECOVERY_CHANNELS[channel]
    flow = request.session.get(FLOWS, {}).get(purpose) or {}
    authorize_action(request, flow.get("destination") or "recovery-completion", sensitive=True)
    snapshot = flow.get("context")
    if not snapshot or flow.get("id") != str(flow_id):
        raise AccountError("invalid_proof")
    subject = User.objects.filter(pk=snapshot["user_id"]).first()
    contact = subject.password_recovery_contact(purpose) if subject else None
    if not contact or not _flow(
        request, purpose, flow_id, context_for(request, purpose, contact, flow_id)
    ):
        raise AccountError("invalid_proof")

    with transaction.atomic(durable=True):
        if channel == "sms":
            if phone_snapshot(contact) != snapshot["phone_revision"]:
                raise AccountError("invalid_proof")
        else:
            lock_emails(contact)
        user = User.objects.select_for_update().filter(pk=subject.pk).first()
        if (
            not user
            or user.security_version != snapshot["security_version"]
            or user.password_recovery_contact(purpose) != contact
        ):
            raise AccountError("invalid_proof")
        _, session = _lock_session(request)
        if session.get(FLOWS, {}).get(purpose) != flow:
            raise AccountError("invalid_proof")
        strong_password(new_password, user)
        consume_proof(request, user, RECOVERY_PROOFS[purpose], proof, flow_id=flow_id)
        user.set_password(new_password)
        advance_security(user, ("password",))
        audit(user, "password_recovered", purpose)

    logout_session(request)
