from django.conf import settings
from django.db import transaction
from django.urls import path
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts import support
from apps.common.private_api import PrivateAPI


class SupportPassword(serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)


class SupportCode(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    code = serializers.RegexField(r"^[0-9]{6}$", trim_whitespace=False, write_only=True)


class SupportSessionOutput(serializers.Serializer):
    expires_at = serializers.DateTimeField()


class SupportStatusOutput(SupportSessionOutput):
    role = serializers.CharField()
    account_id = serializers.IntegerField()
    capabilities = serializers.ListField(child=serializers.CharField())


class ChallengeOutput(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    expires_in = serializers.IntegerField()


def strict_data(request, serializer_type):
    data = request.data
    serializer = serializer_type(data=data)
    if set(data).difference(serializer.fields):
        raise serializers.ValidationError(
            {"non_field_errors": ["Unknown field."]}, code="unknown_field"
        )
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


@method_decorator(sensitive_post_parameters(), name="dispatch")
class Start(PrivateAPI):
    @extend_schema(request=SupportPassword, responses={200: ChallengeOutput})
    @sensitive_variables()
    def post(self, request):
        return Response(support.start(request, **strict_data(request, SupportPassword)))


@method_decorator(sensitive_post_parameters(), name="dispatch")
class Verify(PrivateAPI):
    @extend_schema(request=SupportCode, responses={200: SupportSessionOutput})
    @sensitive_variables()
    def post(self, request):
        key, expires = support.verify(request, **strict_data(request, SupportCode))
        response = Response(SupportSessionOutput({"expires_at": expires}).data)
        response.set_cookie(
            support.COOKIE,
            key,
            max_age=support.SESSION_SECONDS,
            path=support.COOKIE_PATH,
            secure=settings.SESSION_COOKIE_SECURE,
            httponly=True,
            samesite="Strict",
        )
        return response


class Session(PrivateAPI):
    @extend_schema(responses={200: SupportStatusOutput})
    def get(self, request):
        with transaction.atomic():
            actor, _, row = support.require_session(request)
            return Response(
                SupportStatusOutput(
                    {
                        "expires_at": row.expire_date,
                        "role": "PLATFORM_SUPPORT",
                        "account_id": actor.pk,
                        "capabilities": ["tickets", "investigation", "own_performance"],
                    }
                ).data
            )


class Logout(PrivateAPI):
    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        support.end_session(request)
        response = Response(status=204)
        response.delete_cookie(support.COOKIE, path=support.COOKIE_PATH, samesite="Strict")
        return response


urlpatterns = [
    path("session/start/", Start.as_view(), name="support-start"),
    path("session/verify/", Verify.as_view(), name="support-verify"),
    path("session/", Session.as_view(), name="support-session"),
    path("session/logout/", Logout.as_view(), name="support-logout"),
]
