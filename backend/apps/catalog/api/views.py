from types import SimpleNamespace

from config.localization import reference_locale
from django.db import DatabaseError
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.api.exceptions import handle_exception
from apps.accounts.api.serializers import ErrorResponse
from apps.common.api_messages import error_body

from .. import selectors
from .serializers import (
    CatalogEntryResponse,
    CategoryQuery,
    ProfessionQuery,
    ProfessionResponse,
    ServiceTemplateResponse,
    TemplateQuery,
)

CATALOG_ERRORS = dict.fromkeys((400, 406, 503), ErrorResponse)


class CatalogContentNegotiation(DefaultContentNegotiation):
    settings = SimpleNamespace(URL_FORMAT_OVERRIDE=None)


def catalog_exception_handler(error, context):
    if isinstance(error, DatabaseError):
        return Response(
            error_body("catalog_unavailable"),
            status=503,
        )
    return handle_exception(error, context)


class CatalogList(GenericAPIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    content_negotiation_class = CatalogContentNegotiation
    serializer_class = CatalogEntryResponse

    def catalog_response(self, request, query_class, select):
        for name, values in request.query_params.lists():
            if len(values) > 1:
                raise ValidationError(
                    {name: ["Supply this parameter once."]}, code="duplicate_parameter"
                )
        query = query_class(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        filters = dict(query.validated_data)
        language = reference_locale(request, filters.pop("lang", None), "en")
        context = {**self.get_serializer_context(), "lang": language}
        return Response(
            self.get_serializer(select(**filters), many=True, context=context).data,
            headers={"Content-Language": language},
        )

    def get_exception_handler(self):
        return catalog_exception_handler

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response


class BusinessCategoryList(CatalogList):
    @extend_schema(
        parameters=[CategoryQuery],
        responses={200: CatalogEntryResponse(many=True), **CATALOG_ERRORS},
    )
    def get(self, request):
        return self.catalog_response(request, CategoryQuery, selectors.business_categories)


class ProfessionList(CatalogList):
    serializer_class = ProfessionResponse

    @extend_schema(
        parameters=[ProfessionQuery],
        responses={200: ProfessionResponse(many=True), **CATALOG_ERRORS},
    )
    def get(self, request):
        return self.catalog_response(request, ProfessionQuery, selectors.professions)


class ServiceTemplateList(CatalogList):
    serializer_class = ServiceTemplateResponse

    @extend_schema(
        parameters=[TemplateQuery],
        responses={200: ServiceTemplateResponse(many=True), **CATALOG_ERRORS},
    )
    def get(self, request):
        return self.catalog_response(request, TemplateQuery, selectors.service_templates)
