from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from ..models import ProofPurpose
from .authentication import advance_security, audit, authorize_action, lock_actor, refresh_session
from .errors import AccountError
from .reauthentication import consume_proof
from .registration import strong_password


@sensitive_variables()
def _save_password(user, password, event):
    user.set_password(password)
    advance_security(user, ("password",))
    audit(user, event)


@sensitive_variables()
def set_first_password(request, proof, new_password):
    authorize_action(request, request.user.pk, sensitive=True)
    with transaction.atomic(durable=True):
        user = lock_actor(request.user)
        if user.has_usable_password():
            raise AccountError("password_state_conflict", 409)
        strong_password(new_password, user)
        consume_proof(request, user, ProofPurpose.SET_PASSWORD, proof)
        _save_password(user, new_password, "password_set")
    refresh_session(request, user)


@sensitive_variables()
def change_password(request, current_password, new_password):
    authorize_action(request, request.user.pk)
    if not request.user.has_usable_password():
        raise AccountError("password_state_conflict", 409)
    if not check_password(current_password, request.user.password):
        raise AccountError("invalid_credentials")
    with transaction.atomic(durable=True):
        user = lock_actor(request.user)
        if not user.has_usable_password():
            raise AccountError("password_state_conflict", 409)
        if new_password == current_password:
            raise AccountError("password_reuse")
        strong_password(new_password, user)
        _save_password(user, new_password, "password_changed")
    refresh_session(request, user)
