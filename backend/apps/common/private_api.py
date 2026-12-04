"""Small shared HTTP controls for private, bounded JSON endpoints."""

from uuid import uuid4

from rest_framework.generics import GenericAPIView

from apps.accounts.api.exceptions import handle_exception
from apps.accounts.api.permissions import FullSession
from apps.accounts.api.views import BoundedJSONParser


class BoundedJSON(BoundedJSONParser):
    maximum = 32 * 1024


class PrivateAPI(GenericAPIView):
    permission_classes = (FullSession,)
    parser_classes = (BoundedJSON,)

    def dispatch(self, request, *args, **kwargs):
        request.private_request_id = uuid4()
        response = super().dispatch(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Request-ID"] = str(request.private_request_id)
        return response

    def get_exception_handler(self):
        return handle_exception
