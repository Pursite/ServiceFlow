from django.db import DatabaseError
from django.http import JsonResponse
from django.views.csrf import csrf_failure as django_csrf_failure
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.crypto import DeliveryKeyUnavailable

from ..security.redemption import InvalidOtp
from ..security.repository import RateLimited, SecurityUnavailable
from ..services.errors import AccountError

MESSAGES = {
    "validation_error": "Check the submitted fields.",
    "authentication_required": "Sign in to continue.",
    "forbidden": "This operation is unavailable in the current session.",
    "csrf_failed": "The request could not be verified.",
    "email_verification_unavailable": "This email is unavailable for ownership verification.",
    "invalid_credentials": "The credentials are invalid.",
    "invalid_otp": "The code is invalid or expired.",
    "invalid_flow": "Start a new verification flow.",
    "invalid_challenge": "Start a new verification challenge.",
    "invalid_proof": "Reauthenticate to continue.",
    "password_reuse": "Choose a password different from your current password.",
    "weak_password": "Choose a stronger password.",
    "identity_conflict": "This contact could not be assigned.",
    "password_state_conflict": "This password operation is unavailable.",
    "session_changed": "The session changed. Refresh and try again.",
    "rate_limited": "Too many requests. Try again later.",
    "security_unavailable": "Authentication is temporarily unavailable.",
    "request_too_large": "The request body is too large.",
    "unsupported_media_type": "Send an application/json body.",
    "parse_error": "Send a valid JSON object.",
    "reauthentication_unavailable": "This reauthentication method is unavailable.",
    "method_not_allowed": "This method is unavailable.",
}


def error_body(code, **extra):
    return {"error": {"code": code, "message": MESSAGES.get(code, "The request failed."), **extra}}


def csrf_failure(request, reason=""):
    if request.path_info.startswith("/api/v1/"):
        return JsonResponse(
            error_body("csrf_failed"), status=403, headers={"Cache-Control": "no-store"}
        )
    return django_csrf_failure(request, reason=reason)


def handle_exception(error, context):
    if isinstance(error, AccountError):
        return Response(error_body(error.code), status=error.status)
    if isinstance(error, InvalidOtp):
        return Response(error_body("invalid_otp"), status=400)
    if isinstance(error, RateLimited):
        return Response(
            error_body("rate_limited"), status=429, headers={"Retry-After": str(error.retry_after)}
        )
    if isinstance(
        error, (SecurityUnavailable, DatabaseError, ProviderUnavailable, DeliveryKeyUnavailable)
    ):
        return Response(error_body("security_unavailable"), status=503)
    if isinstance(error, ValidationError):
        detail = error.get_codes()
        fields = (
            {
                name: [{"code": str(code), "message": "Check this field."} for code in codes]
                for name, codes in detail.items()
                if isinstance(codes, list)
            }
            if isinstance(detail, dict)
            else {}
        )
        return Response(error_body("validation_error", fields=fields), status=400)
    response = exception_handler(error, context)
    if response is not None:
        code = error.get_codes()
        if code == "not_authenticated":
            code = "authentication_required"
        elif code == "permission_denied":
            code = "forbidden"
        response.data = error_body(code if isinstance(code, str) else "validation_error")
    return response
