from django.urls import path

from ..models import ChallengePurpose as Purpose
from ..services import authentication, passwords, reauthentication, registration
from . import serializers as form
from .views import (
    CsrfView,
    ProfileView,
    SessionView,
    action,
    anonymous_action,
    contact_action,
    session_data,
)

app_name = "accounts_api"

urlpatterns = [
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
    path("accounts/me/", ProfileView.as_view(), name="me"),
    path(
        "accounts/me/reauth/password/",
        action(
            "reauth_password",
            form.PasswordReauthInput,
            reauthentication.reauthenticate_with_password,
            response=form.ProofResponse,
        ),
        name="reauth-password",
    ),
    path(
        "accounts/me/password/set/",
        action(
            "password_set",
            form.PasswordSetInput,
            passwords.set_first_password,
            status=204,
        ),
        name="password-set",
    ),
    path(
        "accounts/me/password/change/",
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
        "register/email",
        "register-email",
        form.EmailRegistrationInput,
        registration.start,
        Purpose.CONFIRM_EMAIL,
        202,
    ),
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
        204,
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

for contact, purpose, forms in (
    (
        "phone",
        Purpose.CHANGE_PHONE,
        (form.PhoneChangeStartInput, form.PhoneChangeVerifyInput, form.PhoneChangeResendInput),
    ),
    (
        "email",
        Purpose.CHANGE_EMAIL,
        (form.EmailChangeStartInput, form.EmailChangeVerifyInput, form.EmailChangeResendInput),
    ),
):
    for step, serializer in zip(("start", "verify", "resend"), forms, strict=True):
        name = f"{step}-{contact}-change"
        urlpatterns.append(
            path(
                f"accounts/me/{contact}/{step}/",
                contact_action(name, serializer, purpose, verify=step == "verify"),
                name=name,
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
            f"accounts/me/reauth/phone/{step}/",
            action(
                name, serializer, reauthentication.phone_action, status=status, response=response
            ),
            name=name,
        )
    )
