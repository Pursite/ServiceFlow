"""Unsigned browser returns can wake verification of an already pinned attempt."""

import hashlib
import hmac
from uuid import UUID

from django.db import DatabaseError, transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.views.decorators.http import require_GET

from apps.scheduling.rate_limits import require_budget_for
from apps.tenants.services import TenantError

from .configuration import config
from .models import PaymentAttempt
from .services import _timeout, scalar


def token_for(attempt):
    value = config().callback_keys.get(attempt.callback_key)
    if value is None:
        return None
    message = (
        f"payments:v1:{attempt.pk}:{attempt.provider}:{attempt.profile}:{attempt.callback_origin}"
    )
    return hmac.new(bytes.fromhex(value), message.encode(), hashlib.sha256).hexdigest()


def callback_url(attempt):
    token = token_for(attempt)
    if token is None:
        return None
    return f"{attempt.callback_origin}/api/v1/payments/callbacks/{attempt.provider}/{attempt.pk}/{token}/"


def _response(result=None):
    if result:
        response = HttpResponseRedirect(f"/app/payments/{result}")
        response.status_code = 303
    else:
        response = HttpResponse(status=404)
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


@require_GET
def zarinpal_return(request, attempt_id: UUID, token: str):
    if len(token) != 64 or len(request.META.get("QUERY_STRING", "")) > 512:
        return _response()
    from django.contrib.auth.models import AnonymousUser
    from redis.exceptions import RedisError

    from apps.accounts.security.repository import SecurityUnavailable

    try:
        # Correlation and provider-specific parsing precede any financial lookup.
        request.user = AnonymousUser()
        require_budget_for(
            request, namespace="payments", operation="callbacks", limits=(1200, 60, 1200)
        )
    except TenantError as error:
        response = HttpResponse(status=error.status)
        if error.retry_after is not None:
            response["Retry-After"] = str(error.retry_after)
        return response
    except RedisError, SecurityUnavailable:
        return HttpResponse(status=503)
    if set(request.GET) != {"Authority", "Status"} or any(
        len(request.GET.getlist(parameter)) != 1 for parameter in request.GET
    ):
        return _response()
    authority, signal = request.GET["Authority"], request.GET["Status"]
    if signal not in ("OK", "NOK") or len(authority) != 36:
        return _response()
    attempt = PaymentAttempt.objects.filter(pk=attempt_id, provider="zarinpal-v4").first()
    expected = token_for(attempt) if attempt else None
    if not expected or not token.isascii() or not hmac.compare_digest(token, expected):
        return _response()
    if attempt.authority and not hmac.compare_digest(attempt.authority, authority):
        return _response()
    # SQL verifies the persisted reference again and never binds a browser-supplied authority.
    try:
        with transaction.atomic():
            _timeout()
            result = scalar(
                "SELECT public.payments_signal(%s, %s, %s)", attempt_id, authority, signal
            )
    except DatabaseError:
        return HttpResponse(
            status=503, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        )
    return _response(result)
