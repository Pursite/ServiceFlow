import json
from functools import partial

from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import permissions
from rest_framework.generics import GenericAPIView, RetrieveUpdateAPIView
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from ..models import RecoveryPurpose
from ..services import (
    authentication,
    identity_changes,
    profile,
    registration,
)
from ..services.errors import AccountError
from . import serializers as forms
from .exceptions import handle_exception
from .permissions import AnonymousSession, FullSession, full_session


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("Non-finite JSON value.")


class BoundedJSONParser(JSONParser):
    @sensitive_variables()
    def parse(self, stream, media_type=None, parser_context=None):
        maximum = 16 * 1024
        raw = stream.read(maximum + 1)
        if len(raw) > maximum:
            raise AccountError("request_too_large", 413)
        try:
            data = json.loads(
                raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant
            )
        except (
            ValueError,
            RecursionError,
        ):
            raise AccountError("parse_error") from None
        if not isinstance(data, dict):
            raise AccountError("parse_error")
        return data


@method_decorator(csrf_protect, name="dispatch")
class AccountsView(GenericAPIView):
    parser_classes = (BoundedJSONParser,)
    permission_classes = (FullSession,)

    def get_exception_handler(self):
        return handle_exception

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response


class CsrfView(AccountsView):
    permission_classes = (permissions.AllowAny,)
    serializer_class = forms.CsrfResponse

    @extend_schema(responses=forms.CsrfResponse)
    def get(self, request):
        authentication.bootstrap_session(request)
        return Response({"csrf_token": get_token(request)})


def session_data(user=None):
    return {
        "state": "authenticated" if user else "anonymous",
        "profile_complete": user.is_profile_complete if user else None,
    }


class SessionView(AccountsView):
    permission_classes = (permissions.AllowAny,)
    serializer_class = forms.SessionResponse

    @extend_schema(responses=forms.SessionResponse)
    def get(self, request):
        return Response(session_data(request.user if full_session(request) else None))


csrf_header = OpenApiParameter(
    "X-CSRFToken",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Masked token from GET /api/v1/account/auth/csrf/ and its matching cookie.",
)


class ProfileView(AccountsView, RetrieveUpdateAPIView):
    http_method_names = ["get", "patch", "head", "options"]
    serializer_class = forms.ProfileResponse

    def get_object(self):
        return self.request.user

    @extend_schema(
        request=forms.ProfileUpdateInput, responses=forms.ProfileResponse, parameters=[csrf_header]
    )
    def patch(self, request, *args, **kwargs):
        form = forms.ProfileUpdateInput(data=request.data)
        form.is_valid(raise_exception=True)
        user = profile.update_profile(request, **form.validated_data)
        return Response(self.get_serializer(user).data)


class ActionView(AccountsView):
    handler = None
    success_status = 200
    representation = None

    @sensitive_variables()
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = self.handler(request, **serializer.validated_data)
        if self.representation:
            result = self.representation(result)
        return Response(result, status=self.success_status)


def action(
    name, serializer, handler, *, access="full", status=200, response=None, representation=None
):
    # Isolate method-level schema metadata for each concrete endpoint.
    @sensitive_variables()
    def post(self, request):
        return ActionView.post(self, request)

    view_class = type(
        f"{name}View",
        (ActionView,),
        {
            "post": extend_schema(
                operation_id="accounts_" + name.replace("-", "_"),
                request=serializer,
                responses={
                    status: response,
                    **dict.fromkeys((400, 403, 409, 413, 415, 429, 503), forms.ErrorResponse),
                },
                parameters=[csrf_header],
            )(post),
            "__module__": __name__,
        },
    )
    permission = {"full": FullSession, "anonymous": AnonymousSession, "any": permissions.AllowAny}
    return view_class.as_view(
        serializer_class=serializer,
        handler=handler,
        permission_classes=(permission[access],),
        success_status=status,
        representation=representation,
    )


@sensitive_variables()
def anonymous_flow(request, *, operation, purpose=None, **data):
    contact = data.pop("email", None) or data.pop("phone_number", None)
    if purpose is None:
        purpose = {
            "email": RecoveryPurpose.EMAIL,
            "sms": RecoveryPurpose.PHONE,
        }[data.pop("channel")]
    result = operation(request, purpose, contact, **data)
    if operation == registration.verify:
        return None if purpose in RecoveryPurpose.values else session_data(result)
    return result


@sensitive_variables()
def contact_flow(request, *, purpose, **data):
    contact = data.pop("email", None) or data.pop("phone_number", None)
    return identity_changes.change_contact(request, purpose, contact, **data)


def anonymous_action(name, form, operation, purpose=None, *, status=202):
    response = {202: forms.FlowResponse, 200: forms.SessionResponse, 204: None}[status]
    return action(
        name,
        form,
        partial(anonymous_flow, operation=operation, purpose=purpose),
        access="anonymous",
        status=status,
        response=response,
    )


def contact_action(name, form, purpose, *, verify=False):
    return action(
        name,
        form,
        partial(contact_flow, purpose=purpose),
        status=200 if verify else 202,
        response=forms.ProfileResponse if verify else forms.QueuedResponse,
        representation=(lambda user: forms.ProfileResponse(user).data) if verify else None,
    )
