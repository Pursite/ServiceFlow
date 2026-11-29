from django.urls import path

from ..models import ChallengePurpose as Purpose
from ..services import (
    authentication,
    identity_changes,
    password_recovery,
    passwords,
    reauthentication,
    registration,
)
from . import serializers as form
from .owner_identity import OwnerIdentityView
from .views import (
    CsrfView,
    ProfileView,
    RecoveryOptionsView,
    SessionView,
    action,
    anonymous_action,
    session_data,
)

app_name = "accounts_api"

urlpatterns = [
    path("me/owner-identity/", OwnerIdentityView.as_view(), name="owner-identity"),
    path("auth/csrf/", CsrfView.as_view(), name="csrf"),
    path("auth/session/", SessionView.as_view(), name="session"),
    path(
        "auth/logout/",
        action(
            "logout",
            form.EmptyInput,
            authentication.logout_session,
            access="any",
            status=204,
        ),
        name="logout",
    ),
    path(
        "auth/logout/all/",
        action(
            "logout_all",
            form.EmptyInput,
            authentication.logout_all_sessions,
            status=204,
        ),
        name="logout-all",
    ),
    path(
        "auth/login/email/",
        action(
            "login_email",
            form.EmailLoginInput,
            authentication.login_with_email,
            access="anonymous",
            response=form.SessionResponse,
            representation=session_data,
        ),
        name="login-email",
    ),
    path("me/", ProfileView.as_view(), name="me"),
    path(
        "auth/register/email/",
        action(
            "register_email",
            form.EmailRegistrationInput,
            registration.register_email,
            access="anonymous",
            status=201,
            response=form.SessionResponse,
            representation=session_data,
        ),
        name="register-email",
    ),
    path("auth/password/recovery/options/", RecoveryOptionsView.as_view(), name="recovery-options"),
    path(
        "auth/password/recovery/complete/",
        action(
            "complete_recovery",
            form.RecoveryCompleteInput,
            password_recovery.complete,
            access="anonymous",
            status=204,
        ),
        name="complete-recovery",
    ),
    path(
        "me/email/change/",
        action(
            "change_email",
            form.EmailChangeInput,
            identity_changes.change_email,
            response=form.ProfileResponse,
            representation=lambda user: form.ProfileResponse(user).data,
        ),
        name="change-email",
    ),
    path(
        "me/reauth/password/",
        action(
            "reauth_password",
            form.PasswordReauthInput,
            reauthentication.reauthenticate_with_password,
            response=form.ProofResponse,
        ),
        name="reauth-password",
    ),
    path(
        "me/password/set/",
        action(
            "password_set",
            form.PasswordSetInput,
            passwords.set_first_password,
            status=204,
        ),
        name="password-set",
    ),
    path(
        "me/password/change/",
        action(
            "password_change",
            form.PasswordChangeInput,
            passwords.change_password,
            status=204,
        ),
        name="password-change",
    ),
]

for route, name, serializer, operation, purpose, status in (
    (
        "email/verify",
        "verify-email",
        form.EmailFlowVerifyInput,
        registration.verify,
        Purpose.CONFIRM_EMAIL,
        200,
    ),
    (
        "email/resend",
        "resend-email",
        form.EmailFlowResendInput,
        registration.resend,
        Purpose.CONFIRM_EMAIL,
        202,
    ),
    (
        "email/reclaim/start",
        "start-email-reclaim",
        form.EmailStartInput,
        registration.start,
        Purpose.RECLAIM_EMAIL,
        202,
    ),
    (
        "email/reclaim/verify",
        "verify-email-reclaim",
        form.EmailReclaimVerifyInput,
        registration.verify,
        Purpose.RECLAIM_EMAIL,
        200,
    ),
    (
        "email/reclaim/resend",
        "resend-email-reclaim",
        form.EmailFlowResendInput,
        registration.resend,
        Purpose.RECLAIM_EMAIL,
        202,
    ),
    (
        "phone/start",
        "start-phone",
        form.PhoneStartInput,
        registration.start,
        Purpose.PHONE_LOGIN,
        202,
    ),
    (
        "phone/verify",
        "verify-phone",
        form.PhoneFlowVerifyInput,
        registration.verify,
        Purpose.PHONE_LOGIN,
        200,
    ),
    (
        "phone/resend",
        "resend-phone",
        form.PhoneFlowResendInput,
        registration.resend,
        Purpose.PHONE_LOGIN,
        202,
    ),
    (
        "password/recovery/start",
        "start-recovery",
        form.RecoveryStartInput,
        registration.start,
        None,
        202,
    ),
    (
        "password/recovery/verify",
        "verify-recovery",
        form.RecoveryVerifyInput,
        registration.verify,
        None,
        200,
    ),
    (
        "password/recovery/resend",
        "resend-recovery",
        form.RecoveryResendInput,
        registration.resend,
        None,
        202,
    ),
):
    urlpatterns.append(
        path(
            f"auth/{route}/",
            anonymous_action(name, serializer, operation, purpose, status=status),
            name=name,
        )
    )

for route, name, handler, forms in (
    (
        "phone",
        "phone-change",
        identity_changes.change_phone,
        (form.PhoneChangeStartInput, form.PhoneChangeVerifyInput, form.PhoneChangeResendInput),
    ),
    (
        "email/ownership",
        "email-ownership",
        identity_changes.verify_email_ownership,
        (form.EmailOwnershipStartInput, form.VerifyInput, form.ResendInput),
    ),
):
    for step, serializer in zip(("start", "verify", "resend"), forms, strict=True):
        operation = f"{step}-{name}"
        verify = step == "verify"
        urlpatterns.append(
            path(
                f"me/{route}/{step}/",
                action(
                    operation,
                    serializer,
                    handler,
                    status=200 if verify else 202,
                    response=form.ProfileResponse if verify else form.QueuedResponse,
                    representation=(lambda user: form.ProfileResponse(user).data)
                    if verify
                    else None,
                ),
                name=operation,
            )
        )

for step, serializer, status, response in (
    ("start", form.PhoneReauthStartInput, 202, form.QueuedResponse),
    ("verify", form.PhoneReauthVerifyInput, 200, form.ProofResponse),
    ("resend", form.PhoneReauthResendInput, 202, form.QueuedResponse),
):
    name = f"{step}-phone-reauth"
    urlpatterns.append(
        path(
            f"me/reauth/phone/{step}/",
            action(
                name, serializer, reauthentication.phone_action, status=status, response=response
            ),
            name=name,
        )
    )
