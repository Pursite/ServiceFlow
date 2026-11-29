import re

from django.conf import settings
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.models import OwnerIdentity
from apps.accounts.services import owner_identity
from apps.accounts.services.errors import AccountError
from apps.common.iran_identifiers import national_id

from .permissions import FullSession
from .serializers import StrictInput, Text
from .views import AccountsView, csrf_header


class OwnerIdentityInput(StrictInput):
    first_name = Text(max_length=150)
    last_name = Text(max_length=150)
    national_id = Text(max_length=32, write_only=True)

    @sensitive_variables()
    def validate_national_id(self, value):
        try:
            return national_id(value)
        except ValueError:
            raise serializers.ValidationError(
                _("Enter a valid national ID."), code="invalid_national_id"
            ) from None


class OwnerIdentityOutput(serializers.Serializer):
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    masked_national_id = serializers.CharField(allow_null=True)
    status = serializers.CharField()
    revision = serializers.IntegerField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    reviewed_at = serializers.DateTimeField(allow_null=True)
    decision_reason = serializers.CharField()
    collection_enabled = serializers.BooleanField()


def output(data):
    return Response(OwnerIdentityOutput(data).data, headers={"ETag": f'"{data["revision"]}"'})


@method_decorator(csrf_protect, name="dispatch")
class OwnerIdentityView(AccountsView):
    permission_classes = (FullSession,)
    serializer_class = OwnerIdentityOutput

    @extend_schema(responses=OwnerIdentityOutput)
    def get(self, request):
        owner_identity.require_owner(request.user.pk)
        row = OwnerIdentity.objects.filter(user=request.user).first()
        return output(owner_identity.projection(request.user, row))

    @extend_schema(
        request=OwnerIdentityInput,
        responses=OwnerIdentityOutput,
        parameters=[
            csrf_header,
            OpenApiParameter("If-Match", str, OpenApiParameter.HEADER, required=True),
        ],
    )
    @sensitive_variables()
    def put(self, request):
        if not settings.OWNER_IDENTITY_COLLECTION_ENABLED:
            raise AccountError("owner_identity_unavailable", 503)
        value = request.headers.get("If-Match")
        if value is None:
            raise AccountError("revision_required", 428)
        if not re.fullmatch(r'"[0-9]{1,19}"', value):
            raise AccountError("validation_error")
        owner_identity.require_owner(request.user.pk)
        form = OwnerIdentityInput(data=request.data)
        form.is_valid(raise_exception=True)
        return output(owner_identity.submit(request, int(value[1:-1]), **form.validated_data))
