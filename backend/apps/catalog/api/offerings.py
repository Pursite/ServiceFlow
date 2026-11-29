from config.localization import reference_locale
from django.utils.translation import gettext as _
from django.utils.translation import override
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework.pagination import PageNumberPagination

from apps.tenants import api as tenant_api
from apps.tenants import services as tenants

from .. import offerings as commands
from .. import tenant_selectors as reads
from ..currency import format_price
from ..models import ServiceKind
from ..text import localized_name
from . import offering_serializers as s

LANG = OpenApiParameter("lang", str, enum=["en", "fa"])
CURSOR = tenant_api.CURSOR
ACTIVE = OpenApiParameter("is_active", str, enum=["true", "false"])
PROVIDER = OpenApiParameter("provider_id", OpenApiTypes.UUID)
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201])


def query(request, serializer_type):
    serializer = serializer_type(data=request.query_params.dict())
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def public_offering(row, lang):
    name, description = reads.display_text(row, lang)
    exponent = row.tenant.service_currency_minor_units
    return {
        "id": row.pk,
        "service_id": row.service_id,
        "name": name,
        "description": description,
        "price_amount": format_price(row.price_minor_units, exponent)
        if exponent is not None
        else None,
        "currency": row.tenant.service_currency_code,
        "duration_minutes": row.duration_minutes,
        "configuration_revision": str(row.revision),
    }


def private_offering(row):
    return {
        **public_offering(row, "en"),
        "provider_id": row.staff_profile_id,
        "provider_display_name": row.staff_profile.display_name,
        "provider_membership_status": row.staff_profile.membership.status,
        "definition_kind": row.definition_kind,
        "template_slug": row.service.template.slug if row.service.template_id else None,
        "base_text": {field: getattr(row.service, field) for field in commands.TEXT_FIELDS},
        "overrides": {field: getattr(row, f"{field}_override") for field in commands.TEXT_FIELDS},
        "currency_minor_units": row.tenant.service_currency_minor_units,
        "buffer_before_minutes": row.buffer_before_minutes,
        "buffer_after_minutes": row.buffer_after_minutes,
        "is_active": row.is_active,
        "revision": str(row.revision),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def offering_response(row, status=200):
    return tenant_api.with_revision(s.PrivateOffering(private_offering(row)).data, row, status)


def public_provider(profile, lang):
    short_reference = profile.pk.hex[:8]
    with override(lang):
        fallback = _("Service provider %(reference)s") % {"reference": short_reference}
    return {
        "id": profile.pk,
        "display_name": profile.display_name.strip() or fallback,
        "biography": profile.biography,
        "professions": [
            {"slug": row.slug, "display_name": localized_name(row, lang)}
            for row in profile.public_professions
        ],
    }


class OfferingPagination(tenant_api.TenantPagination):
    ordering = "pk"


class TemplatePagination(PageNumberPagination):
    page_size = 25
    last_page_strings = ()


class CurrencyView(tenant_api.PrivateView):
    @tenant_api.schema(s.CurrencyResult, query=(ETAG,))
    def get(self, request, tenant_id):
        tenant, member = commands.workspace(request, tenant_id)
        data = s.CurrencyResult(commands.configuration(tenant, member)).data
        return tenant_api.with_revision(data, tenant)

    @tenant_api.schema(s.CurrencyResult, s.CurrencyInput, version=True, query=(ETAG,))
    def put(self, request, tenant_id):
        values = tenant_api.validated(request, s.CurrencyInput)
        data = commands.configure_currency(
            request, tenant_id, tenant_api.revision(request), values["code"]
        )
        return tenant_api.with_revision(s.CurrencyResult(data).data, data["revision"])


class TemplateBrowse(tenant_api.PrivateView):
    pagination_class = TemplatePagination
    query_fields = ("search", "scope", "lang", "page")

    @tenant_api.schema(
        s.RecommendedTemplate(many=True),
        query=(
            LANG,
            OpenApiParameter("search", str),
            OpenApiParameter("scope", str, enum=["recommended", "all"]),
            OpenApiParameter("page", int),
        ),
    )
    def get(self, request, tenant_id):
        tenant, member = commands.workspace(request, tenant_id)
        values = query(request, s.TemplateBrowseQuery)
        page = self.paginate_queryset(
            reads.templates(tenant, member, values.get("search", ""), values["scope"])
        )
        data = s.RecommendedTemplate(
            page, many=True, context={"lang": reference_locale(request, values.get("lang"), "en")}
        ).data
        response = self.get_paginated_response(data)
        response["Content-Language"] = reference_locale(request, values.get("lang"), "en")
        return response


class OfferingsPage(tenant_api.PrivateView):
    pagination_class = OfferingPagination
    query_fields = ("is_active", "cursor")

    def list_offerings(self, request, tenant_id, *, operator=False):
        roles = tenants.OPERATORS if operator else tenants.ALL_ROLES
        tenant, member = commands.workspace(request, tenant_id, roles)
        values = query(request, s.ProviderOfferingQuery if operator else s.OfferingQuery)
        rows = reads.member_offerings(tenant, member)
        provider_id = values.get("provider_id")
        if not operator:
            rows = rows.filter(staff_profile_id=member.pk)
        elif provider_id:
            tenants.staff_target(tenant, member, provider_id)
            rows = rows.filter(staff_profile_id=provider_id)
        if "is_active" in values:
            rows = rows.filter(is_active=values["is_active"] == "true")
        data = s.PrivateOffering(
            [private_offering(row) for row in self.paginate_queryset(rows)], many=True
        ).data
        return self.get_paginated_response(data)


class MyOfferings(OfferingsPage):
    @tenant_api.schema(s.PrivateOffering(many=True), query=(ACTIVE, CURSOR))
    def get(self, request, tenant_id):
        return self.list_offerings(request, tenant_id)


class ProviderOfferings(OfferingsPage):
    query_fields = (*OfferingsPage.query_fields, "provider_id")

    @tenant_api.schema(s.PrivateOffering(many=True), query=(ACTIVE, CURSOR, PROVIDER))
    def get(self, request, tenant_id):
        return self.list_offerings(request, tenant_id, operator=True)


class CreateOffering(tenant_api.PrivateView):
    def create(self, request, tenant_id, kind, serializer):
        row, replay = commands.create(
            request,
            tenant_id,
            tenant_api.idempotency_key(request),
            kind,
            tenant_api.validated(request, serializer),
        )
        return offering_response(row, 200 if replay else 201)


class FromTemplate(CreateOffering):
    @tenant_api.schema(
        s.PrivateOffering, s.CreateTemplate, key=True, status=201, replay=True, query=(ETAG,)
    )
    def post(self, request, tenant_id):
        return self.create(request, tenant_id, ServiceKind.TEMPLATE, s.CreateTemplate)


class CustomOffering(CreateOffering):
    @tenant_api.schema(
        s.PrivateOffering, s.CreateCustom, key=True, status=201, replay=True, query=(ETAG,)
    )
    def post(self, request, tenant_id):
        return self.create(request, tenant_id, ServiceKind.CUSTOM, s.CreateCustom)


class MyOffering(tenant_api.PrivateView):
    @tenant_api.schema(s.PrivateOffering, query=(ETAG,))
    def get(self, request, tenant_id, offering_id):
        tenant, member = commands.workspace(request, tenant_id)
        row = (
            reads.member_offerings(tenant, member)
            .filter(staff_profile_id=member.pk, pk=offering_id)
            .first()
        )
        if row is None:
            tenants.fail("not_found", 404)
        return offering_response(row)

    @tenant_api.schema(s.PrivateOffering, s.UpdateOffering, version=True, query=(ETAG,))
    def patch(self, request, tenant_id, offering_id):
        row = commands.update(
            request,
            tenant_id,
            offering_id,
            tenant_api.revision(request),
            tenant_api.validated(request, s.UpdateOffering),
        )
        return offering_response(row)


class Activation(tenant_api.PrivateView):
    @tenant_api.schema(s.PrivateOffering, s.Activation, version=True, query=(ETAG,))
    def put(self, request, tenant_id, offering_id):
        row = commands.update(
            request,
            tenant_id,
            offering_id,
            tenant_api.revision(request),
            tenant_api.validated(request, s.Activation),
            activation=True,
        )
        return offering_response(row)


class OwnerOverride(tenant_api.PrivateView):
    @tenant_api.schema(s.PrivateOffering, s.OverrideTerms, version=True, query=(ETAG,))
    def patch(self, request, tenant_id, provider_id, offering_id):
        row = commands.update(
            request,
            tenant_id,
            offering_id,
            tenant_api.revision(request),
            tenant_api.validated(request, s.OverrideTerms),
            provider_id=provider_id,
        )
        return offering_response(row)


class PublicMenu(tenant_api.PublicView):
    pagination_class = OfferingPagination
    query_fields = ("lang", "cursor")


class PublicProviders(PublicMenu):
    @tenant_api.schema(s.PublicProvider(many=True), query=(LANG, CURSOR))
    def get(self, request, tenant_id):
        tenant = self.approved(tenant_id)
        if not hasattr(tenant, "location"):
            tenants.fail("not_found", 404)
        lang = reference_locale(request, query(request, s.PublicQuery).get("lang"), "en")
        rows = self.paginate_queryset(reads.public_provider_list(tenant_id))
        response = self.get_paginated_response(
            s.PublicProvider([public_provider(row, lang) for row in rows], many=True).data
        )
        response["Content-Language"] = lang
        return response


class PublicServices(PublicMenu):
    @tenant_api.schema(s.PublicOffering(many=True), query=(LANG, CURSOR))
    def get(self, request, tenant_id, provider_id):
        lang = reference_locale(request, query(request, s.PublicQuery).get("lang"), "en")
        if not reads.eligible_providers(tenant_id).filter(pk=provider_id).exists():
            tenants.fail("not_found", 404)
        rows = self.paginate_queryset(reads.public_offerings(tenant_id, provider_id))
        response = self.get_paginated_response(
            s.PublicOffering([public_offering(row, lang) for row in rows], many=True).data
        )
        response["Content-Language"] = lang
        return response
