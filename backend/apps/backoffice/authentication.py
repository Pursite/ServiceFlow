from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication, SessionAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated

from apps.accounts import owner_auth
from apps.accounts.security.request_budgets import consume
from apps.common.private_api import PrivateAPI


class OwnerAuthentication(BaseAuthentication):
    def authenticate(self, request):
        SessionAuthentication().enforce_csrf(request)
        owner, _, row = owner_auth.require_session(request)
        unsafe = request.method not in ("GET", "HEAD", "OPTIONS")
        consume(
            request,
            namespace="backoffice-owner",
            operation="write" if unsafe else "read",
            subject=owner.pk,
            limits=(10, 40, 240) if unsafe else (60, 240, 1_200),
        )
        return owner, row


class OwnerAPI(PrivateAPI):
    authentication_classes = (OwnerAuthentication,)
    permission_classes = (IsAuthenticated,)


class OwnerEntryAPI(PrivateAPI):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        SessionAuthentication().enforce_csrf(request)


class OwnerCookieSchema(OpenApiAuthenticationExtension):
    target_class = "apps.backoffice.authentication.OwnerAuthentication"
    name = "backofficeOwnerCookie"

    def get_security_definition(self, auto_schema):
        return {"type": "apiKey", "in": "cookie", "name": owner_auth.COOKIE}
