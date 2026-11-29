from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import Http404
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

from apps.common.api_messages import error_body, field_message
from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.crypto import DeliveryKeyUnavailable

from ..security.redemption import InvalidOtp
from ..security.repository import RateLimited, SecurityUnavailable
from ..services.errors import AccountError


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
                name: [
                    {"code": str(code), "message": field_message(name, str(code))} for code in codes
                ]
                for name, codes in detail.items()
                if isinstance(codes, list)
            }
            if isinstance(detail, dict)
            else {}
        )
        return Response(error_body("validation_error", fields=fields), status=400)
    response = exception_handler(error, context)
    if response is not None:
        code = (
            "not_found"
            if isinstance(error, Http404)
            else "forbidden"
            if isinstance(error, PermissionDenied)
            else error.get_codes()
        )
        if code == "not_authenticated":
            code = "authentication_required"
        elif code == "permission_denied":
            code = "forbidden"
        response.data = error_body(code if isinstance(code, str) else "validation_error")
    return response
