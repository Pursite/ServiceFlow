from django.conf import settings
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts import owner_auth
from apps.accounts.api.support import strict_data
from apps.accounts.security.request_budgets import consume
from apps.accounts.services.authentication import audit
from apps.accounts.services.errors import AccountError
from apps.tenants.api import query_params

from .authentication import OwnerAPI, OwnerEntryAPI

OWNER_CAPABILITIES = ("tickets", "investigation", "management", "all_performance", "assignment")


class FreshCredentials(serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)
    code = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False, write_only=True)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError("Unknown credential field.")
        return super().to_internal_value(data)


class LoginInput(FreshCredentials):
    username = serializers.CharField(max_length=150, trim_whitespace=False)


class SessionOutput(serializers.Serializer):
    role = serializers.CharField()
    account_id = serializers.IntegerField()
    expires_at = serializers.DateTimeField()
    capabilities = serializers.ListField(child=serializers.CharField())


def projection(owner, expires):
    return SessionOutput(
        {
            "role": "SITE_OWNER",
            "account_id": owner.pk,
            "expires_at": expires,
            "capabilities": OWNER_CAPABILITIES,
        }
    ).data


class Login(OwnerEntryAPI):
    @extend_schema(request=LoginInput, responses={200: SessionOutput})
    @sensitive_variables()
    def post(self, request):
        query_params(request)
        if not owner_auth.available():
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        consume(
            request,
            namespace="backoffice-owner",
            operation="login",
            subject=settings.SITE_OWNER_USER_ID,
            limits=(5, 15, 30),
            window=300,
        )
        try:
            owner, key, expires = owner_auth.login(request, **strict_data(request, LoginInput))
        except AccountError as error:
            if error.code in ("invalid_credentials", "owner_code_reused"):
                audit(None, "backoffice_owner_login_rejected", "backoffice", outcome="denied")
            raise
        response = Response(projection(owner, expires))
        response.set_cookie(
            owner_auth.COOKIE,
            key,
            max_age=owner_auth.SESSION_SECONDS,
            path=owner_auth.COOKIE_PATH,
            httponly=True,
            samesite="Strict",
            secure=settings.SESSION_COOKIE_SECURE,
        )
        return response


class Session(OwnerAPI):
    @extend_schema(responses={200: SessionOutput})
    def get(self, request):
        query_params(request)
        return Response(projection(request.user, request.auth.expire_date))


class Logout(OwnerEntryAPI):
    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        query_params(request)
        strict_data(request, serializers.Serializer)
        owner_auth.logout(request)
        response = Response(status=204)
        response.delete_cookie(owner_auth.COOKIE, path=owner_auth.COOKIE_PATH, samesite="Strict")
        return response
