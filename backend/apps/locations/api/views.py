from config.localization import reference_locale
from django.db import DatabaseError
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.api.exceptions import handle_exception
from apps.accounts.api.permissions import FullSession
from apps.accounts.api.serializers import ErrorResponse
from apps.accounts.api.views import BoundedJSONParser, csrf_header
from apps.common.api_messages import error_body

from .. import selectors, services
from . import serializers as forms

CATALOG_ERRORS = dict.fromkeys((400, 404, 503), ErrorResponse)
PREFERENCE_WRITE_ERRORS = dict.fromkeys((400, 403, 409, 413, 415, 503), ErrorResponse)


def location_exception_handler(error, context):
    if isinstance(error, services.InvalidSelection):
        error = ValidationError({error.field: ["Check this location."]}, code=error.code)
    if isinstance(error, DatabaseError):
        return Response(
            error_body("location_unavailable"),
            status=503,
        )
    if isinstance(error, NotFound):
        return Response(
            error_body("not_found", variant="location_not_found"),
            status=404,
        )
    return handle_exception(error, context)


def validated_query(request, serializer_class):
    for name, values in request.query_params.lists():
        if len(values) > 1:
            raise ValidationError(
                {name: ["Supply this parameter once."]}, code="duplicate_parameter"
            )
    serializer = serializer_class(data=request.query_params.dict())
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class LocationView(GenericAPIView):
    def location_query(self, request, serializer_class):
        filters = validated_query(request, serializer_class)
        self.language = reference_locale(request, filters.pop("lang", None))
        return filters

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "lang": getattr(self, "language", None)}

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        if language := getattr(self, "language", None):
            if 200 <= response.status_code < 300:
                response["Content-Language"] = language
        return response

    def get_exception_handler(self):
        return location_exception_handler


class CatalogView(LocationView):
    authentication_classes = ()
    permission_classes = (AllowAny,)


class CountryList(CatalogView):
    serializer_class = forms.CountryResponse

    @extend_schema(
        parameters=[forms.CountryQuery],
        responses={200: forms.CountryResponse(many=True), **CATALOG_ERRORS},
    )
    def get(self, request):
        return Response(
            self.get_serializer(
                selectors.active_countries(
                    **self.location_query(request, forms.CountryQuery), language=self.language
                ),
                many=True,
            ).data
        )


class RegionList(CatalogView):
    serializer_class = forms.RegionResponse

    @extend_schema(
        parameters=[forms.RegionQuery],
        responses={200: forms.RegionResponse(many=True), **CATALOG_ERRORS},
    )
    def get(self, request):
        filters = self.location_query(request, forms.RegionQuery)
        return Response(
            self.get_serializer(
                selectors.active_regions(**filters, language=self.language), many=True
            ).data
        )


class CityPagination(PageNumberPagination):
    page_size = 25


class CityList(CatalogView):
    serializer_class = forms.CityResponse
    pagination_class = CityPagination

    @extend_schema(
        parameters=[forms.CityFilters],
        responses={200: forms.CityResponse(many=True), **CATALOG_ERRORS},
    )
    def get(self, request):
        filters = self.location_query(request, forms.CityQuery)
        filters.pop("page", None)
        if region_id := filters.get("region_id"):
            if not any(region.pk == region_id for region in selectors.active_regions()):
                raise ValidationError(
                    {"region_id": ["Select a region in this country."]},
                    code="region_country_mismatch",
                )
        page = self.paginate_queryset(selectors.search_cities(**filters, language=self.language))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class CityDetail(CatalogView):
    serializer_class = forms.CityResponse

    @extend_schema(
        parameters=[
            forms.LanguageQuery,
            OpenApiParameter("id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        ],
        responses={200: forms.CityResponse, **CATALOG_ERRORS},
    )
    def get(self, request, id):
        self.location_query(request, forms.LanguageQuery)
        serializer = forms.CityDetailInput(data={"city_id": id})
        serializer.is_valid(raise_exception=True)
        city = selectors.active_cities().filter(pk=serializer.validated_data["city_id"]).first()
        if city is None:
            raise NotFound()
        return Response(self.get_serializer(city).data)


@method_decorator(csrf_protect, name="dispatch")
class PreferenceView(LocationView):
    authentication_classes = (SessionAuthentication,)
    permission_classes = (FullSession,)
    parser_classes = (BoundedJSONParser,)
    serializer_class = forms.PreferenceResponse

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    def preference_response(self, preference):
        if preference is None or not preference.is_available:
            preference = {
                "city": None,
                "updated_at": preference.updated_at if preference else None,
                "is_available": False,
            }
        return Response(self.get_serializer(preference).data)

    @extend_schema(
        parameters=[forms.LanguageQuery],
        responses={
            200: forms.PreferenceResponse,
            400: ErrorResponse,
            403: ErrorResponse,
            503: ErrorResponse,
        },
    )
    def get(self, request):
        self.location_query(request, forms.LanguageQuery)
        return self.preference_response(selectors.user_preference(request.user))

    @extend_schema(
        parameters=[csrf_header, forms.LanguageQuery],
        request=forms.PreferenceInput,
        responses={200: forms.PreferenceResponse, **PREFERENCE_WRITE_ERRORS},
    )
    def put(self, request):
        self.location_query(request, forms.LanguageQuery)
        serializer = forms.PreferenceInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.preference_response(
            services.set_preference(request.user, **serializer.validated_data)
        )

    @extend_schema(
        parameters=[csrf_header], request=None, responses={204: None, **PREFERENCE_WRITE_ERRORS}
    )
    def delete(self, request):
        if request.data:
            raise ValidationError("Send DELETE without a request body.")
        services.clear_preference(request.user)
        return Response(status=204)
