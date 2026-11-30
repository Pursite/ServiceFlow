from types import SimpleNamespace
from uuid import UUID, uuid4

from config.localization import reference_locale
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction
from django.db.models import OuterRef, Subquery
from django.http import Http404, JsonResponse
from django.utils.decorators import method_decorator
from django.utils.translation import get_language
from django.views.decorators.csrf import csrf_protect
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.pagination import CursorPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.api.exceptions import handle_exception
from apps.accounts.api.permissions import FullSession
from apps.accounts.api.serializers import ErrorResponse
from apps.accounts.api.views import BoundedJSONParser
from apps.catalog.models import Profession
from apps.catalog.tenant_selectors import eligible_providers
from apps.common.api_messages import error_body, field_message

from . import invitations, media
from . import serializers as s
from . import services as svc
from .models import (
    BusinessImage,
    InvitationDeliveryIntent,
    InvitationStatus,
    MediaState,
    MemberStatus,
    Role,
    TenantLegalDetails,
    TenantStatus,
)
from .publication import publishable_tenants

ERRORS = dict.fromkeys((400, 403, 404, 409, 412, 413, 415, 428, 429, 503), ErrorResponse)
IF_MATCH = OpenApiParameter("If-Match", str, OpenApiParameter.HEADER, required=True)
IDEMPOTENCY = OpenApiParameter(
    "Idempotency-Key", OpenApiTypes.UUID, OpenApiParameter.HEADER, required=True
)
CSRF = OpenApiParameter("X-CSRFToken", str, OpenApiParameter.HEADER, required=True)
CURSOR = OpenApiParameter("cursor", str)
ROLE = OpenApiParameter("role", str)
STATUS = OpenApiParameter("status", str)


def schema(
    output, input_type=None, *, version=False, key=False, query=(), status=200, replay=False
):
    parameters = list(query)
    if input_type is not None:
        parameters.append(CSRF)
    if version:
        parameters.append(IF_MATCH)
    if key:
        parameters.append(IDEMPOTENCY)
    responses = output if isinstance(output, dict) else {status: output, **ERRORS}
    if replay:
        responses[200] = output
    return extend_schema(request=input_type, responses=responses, parameters=parameters)


def api_exception(error, context):
    if isinstance(error, (Http404, PermissionDenied)):
        return Response(
            error_body(
                "not_found" if isinstance(error, Http404) else "forbidden", variant="tenant_access"
            ),
            status=404 if isinstance(error, Http404) else 403,
        )
    if isinstance(error, DatabaseError):
        error = svc.TenantError("tenant_unavailable", 503)
    if isinstance(error, svc.TenantError):
        extras = {}
        if error.fields:
            extras["fields"] = {
                field: [
                    {
                        "code": issue["code"],
                        "message": str(issue["message"])
                        if "message" in issue
                        else field_message(field, issue["code"]),
                    }
                    for issue in issues
                ]
                for field, issues in error.fields.items()
            }
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after is not None else None
        return Response(error_body(error.code, **extras), status=error.status, headers=headers)
    return handle_exception(error, context)


def query_params(request, *allowed):
    for key, values in request.query_params.lists():
        if key not in allowed:
            raise ValidationError(
                {"non_field_errors": ["Unknown query parameter."]}, code="unknown_field"
            )
        if len(values) != 1:
            raise ValidationError({key: ["Supply the parameter once."]}, code="duplicate_parameter")
    return request.query_params


def validated(request, serializer_type):
    if hasattr(request.data, "lists") and any(
        len(values) != 1 for _, values in request.data.lists()
    ):
        raise ValidationError(
            {"non_field_errors": ["Supply each field once."]}, code="duplicate_parameter"
        )
    data = request.data.dict() if hasattr(request.data, "dict") else request.data
    serializer = serializer_type(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def revision(request):
    value = request.headers.get("If-Match")
    if value is None:
        return None
    if (
        len(value) < 3
        or len(value) > 21
        or value[0] != '"'
        or value[-1] != '"'
        or not value[1:-1].isascii()
        or not value[1:-1].isdigit()
    ):
        raise ValidationError({"revision": ["Supply a quoted revision number."]}, code="invalid")
    return int(value[1:-1])


def idempotency_key(request):
    try:
        return UUID(request.headers.get("Idempotency-Key", ""))
    except ValueError:
        raise ValidationError(
            {"idempotency_key": ["Supply an idempotency UUID."]}, code="invalid"
        ) from None


def with_revision(data, tenant_or_revision, status=200):
    value = (
        tenant_or_revision if isinstance(tenant_or_revision, int) else tenant_or_revision.revision
    )
    return Response(data, status=status, headers={"ETag": f'"{value}"'})


class NoFormatOverride(DefaultContentNegotiation):
    settings = SimpleNamespace(URL_FORMAT_OVERRIDE=None)


class TenantJSONParser(BoundedJSONParser):
    maximum = 32 * 1024


class BoundedMultipart(MultiPartParser):
    def parse(self, stream, media_type=None, parser_context=None):
        from io import BytesIO

        raw = stream.read(media.MAX_MULTIPART_BYTES + 1)
        if len(raw) > media.MAX_MULTIPART_BYTES:
            svc.fail("request_too_large", 413)
        return super().parse(BytesIO(raw), media_type, parser_context)


class TenantPagination(CursorPagination):
    page_size = 25
    ordering = ("-created_at", "-id")


@method_decorator(csrf_protect, name="dispatch")
class PrivateView(GenericAPIView):
    serializer_class = s.Empty
    permission_classes = (FullSession,)
    parser_classes = (TenantJSONParser,)
    content_negotiation_class = NoFormatOverride
    query_fields = ()

    def dispatch(self, request, *args, **kwargs):
        request.correlation_id = uuid4()
        return super().dispatch(request, *args, **kwargs)

    def get_exception_handler(self):
        return api_exception

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        query_params(request, *(self.query_fields if request.method in ("GET", "HEAD") else ()))

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        response["X-Request-ID"] = str(request.correlation_id)
        return response


class PageView(PrivateView):
    pagination_class = TenantPagination

    def page(self, queryset, serializer_type):
        return self.get_paginated_response(
            serializer_type(self.paginate_queryset(queryset), many=True).data
        )


def label(item, language):
    return (item.name_fa if language == "fa" else item.name_en) or item.name


def location_payload(location, *, public=False, language=None):
    if location is None:
        return None
    language = language or get_language()
    country = location.region.country if location.region_id else location.fallback_country
    payload = {
        "country_code": country.pk,
        "country_name": label(country, language),
        "region_id": location.region_id,
        "administrative_area": label(location.region, language)
        if location.region_id
        else location.administrative_area_text,
        "administrative_area_source": "catalog" if location.region_id else "provided",
        "city_id": location.city_id,
        "city_name": label(location.city, language),
        "address": location.address,
        "address_detail": location.address_detail,
        "postal_code": location.postal_code,
        "has_building_number": location.has_building_number,
        "building_number": location.building_number,
        "floor": location.floor,
        "unit": location.unit,
    }
    serializer = s.LocationOutput if public else s.PrivateLocationOutput
    if not public:
        payload.update(
            operational_timezone=location.operational_timezone,
            timezone_source=location.timezone_source,
            address_confirmed_at=location.address_confirmed_at,
        )
    return serializer(payload).data


def summary(member):
    tenant = member.tenant
    return {
        "id": tenant.pk,
        "name": tenant.name,
        "status": tenant.status,
        "mode": tenant.mode,
        "membership_id": member.pk,
        "role": member.role,
    }


def contact(tenant):
    return {
        key: getattr(tenant, key)
        for key in ("description", "contact_phone", "public_email", "website", "social_links")
    }


def detail(tenant, member):
    is_owner = member.role == Role.OWNER
    restricted = not is_owner and tenant.status in (TenantStatus.SUSPENDED, TenantStatus.ARCHIVED)
    if restricted:
        return s.WorkspaceSummary(summary(member)).data
    can_edit = tenant.status not in (TenantStatus.ARCHIVED, TenantStatus.SUSPENDED)
    capabilities = ["professional_profile"] if can_edit else []
    if (is_owner or member.role == Role.MANAGER) and (
        can_edit or is_owner and tenant.status == TenantStatus.SUSPENDED
    ):
        capabilities.extend(["edit_location", "edit_profile", "manage_images"])
    if can_edit:
        capabilities.append("configure_services")
    if (can_edit and member.role in svc.OPERATORS) or is_owner:
        capabilities.append("view_provider_offerings")
    if can_edit and is_owner:
        capabilities.extend(["override_provider_terms", "manage_service_currency"])
    if can_edit and member.role in svc.OPERATORS:
        capabilities.extend(["list_team", "invite_employees"])
    if is_owner and can_edit:
        capabilities.extend(
            [
                "edit_identity",
                "manage_provider",
                "manage_roles",
                "manage_professions",
                "invite_managers",
                "submit",
            ]
        )
    if is_owner and tenant.status == TenantStatus.SUSPENDED:
        capabilities.append("edit_identity")
    if is_owner and tenant.status != TenantStatus.ARCHIVED:
        capabilities.append("archive")
    data = {
        **summary(member),
        **contact(tenant),
        "category_slug": tenant.category.slug if tenant.category_id else None,
        "location": location_payload(svc.location_for(tenant)),
        "revision": tenant.revision,
        "moderation_code": tenant.moderation_code if is_owner else "",
        "moderation_note": tenant.moderation_note if is_owner else "",
        "registration_completed_at": tenant.registration_completed_at,
        "capabilities": capabilities,
    }
    return s.TenantDetail(data).data


def image_output(image, *, public=False):
    prefix = "/api/v1/tenants/public/" if public else "/api/v1/tenants/"
    image.content_url = f"{prefix}{image.tenant_id}/images/{image.pk}/content/"
    return s.ImageOutput(image).data


def images_for(tenant):
    return tenant.images.select_related("media_object").filter(
        media_object__tenant=tenant, media_object__state=MediaState.ATTACHED
    )


def member_output(member):
    return s.MemberOutput(member).data


def with_delivery(rows):
    latest = InvitationDeliveryIntent.objects.filter(invitation_id=OuterRef("pk")).order_by(
        "-generation"
    )
    return rows.select_related("tenant").annotate(
        delivery_status=Subquery(latest.values("status")[:1])
    )


def invitation_output(row):
    row = with_delivery(type(row).objects.filter(pk=row.pk)).get()
    return s.ManagedInvitationOutput(row).data


class WorkspaceList(PageView):
    query_fields = ("cursor",)

    @schema(s.WorkspaceSummary(many=True), query=(CURSOR,))
    def get(self, request):
        query_params(request, "cursor")
        members = svc.active_memberships(request.user).select_related("tenant")
        page = self.paginate_queryset(members)
        return self.get_paginated_response(
            s.WorkspaceSummary([summary(item) for item in page], many=True).data
        )


class Draft(PrivateView):
    @schema(s.TenantDetail, s.Empty, key=True, status=201, replay=True)
    def post(self, request):
        validated(request, s.Empty)
        tenant, replay = svc.create_draft(request, idempotency_key(request))
        _, member = svc.workspace(request, tenant.pk)
        return with_revision(detail(tenant, member), tenant, 200 if replay else 201)


class Detail(PrivateView):
    @schema(s.TenantDetail)
    def get(self, request, tenant_id):
        tenant, member = svc.workspace(request, tenant_id)
        return with_revision(detail(tenant, member), tenant)


class Progress(PrivateView):
    @schema(s.ProgressOutput)
    def get(self, request, tenant_id):
        tenant, member = svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        location = svc.location_for(tenant)
        missing = svc.missing_fields(tenant)
        if (
            not tenant.registration_completed_at
            and tenant.category_id
            and not tenant.category.is_active
        ):
            missing.append("category_slug")
        reconfirm = bool(location and not svc.location_matches(location))
        owner = member.role == Role.OWNER
        if not owner:
            missing = [
                field for field in missing if field not in ("owner_identity", "legal_details")
            ]
        data = {
            "missing_fields": missing,
            "location_needs_confirmation": reconfirm,
            "completed_at": tenant.registration_completed_at,
            "status": tenant.status,
            "can_complete": member.role == Role.OWNER
            and not missing
            and not reconfirm
            and not tenant.registration_completed_at
            and tenant.status == TenantStatus.DRAFT,
            "can_submit": member.role == Role.OWNER
            and not missing
            and not reconfirm
            and bool(tenant.registration_completed_at)
            and tenant.status in (TenantStatus.DRAFT, TenantStatus.REJECTED),
        }
        if owner:
            data.update(
                owner_identity_status=svc.identity_status(tenant),
                legal_details_complete=TenantLegalDetails.objects.filter(tenant=tenant).exists(),
            )
        return with_revision(s.ProgressOutput(data).data, tenant)


class Profile(PrivateView):
    @schema(s.TenantDetail, s.ProfileInput, version=True)
    def patch(self, request, tenant_id):
        data = dict(validated(request, s.ProfileInput))
        with svc.authorized(request, tenant_id, allow_suspended=True) as (tenant, member, actor):
            svc.check_revision(tenant, revision(request))
            svc.change_profile(tenant, member, actor, data)
            return with_revision(detail(tenant, member), tenant)


class ModeView(PrivateView):
    @schema(s.TenantDetail, s.ModeInput, version=True)
    def put(self, request, tenant_id):
        data = validated(request, s.ModeInput)
        with svc.authorized(request, tenant_id, svc.OWNER) as (tenant, member, actor):
            svc.check_revision(tenant, revision(request))
            svc.change_mode(tenant, actor, data["mode"])
            return with_revision(detail(tenant, member), tenant)


class Location(PrivateView):
    @schema(s.PrivateLocationOutput(allow_null=True))
    def get(self, request, tenant_id):
        tenant, _ = svc.workspace(request, tenant_id, restricted=True)
        return with_revision(location_payload(svc.location_for(tenant)), tenant)

    @schema(s.PrivateLocationOutput, s.LocationInput, version=True)
    def put(self, request, tenant_id):
        data = dict(validated(request, s.LocationInput))
        with svc.authorized(request, tenant_id, allow_suspended=True) as (tenant, _, actor):
            svc.check_revision(tenant, revision(request))
            return with_revision(location_payload(svc.change_location(tenant, actor, data)), tenant)


class LegalDetails(PrivateView):
    @schema(s.LegalDetailsOutput(allow_null=True))
    def get(self, request, tenant_id):
        tenant, _ = svc.workspace(request, tenant_id, svc.OWNER, restricted=True)
        row = TenantLegalDetails.objects.filter(tenant=tenant).first()
        row_data = s.LegalDetailsOutput(row).data if row else None
        return with_revision(row_data, tenant)

    @schema(s.LegalDetailsOutput, s.LegalDetailsInput, version=True)
    def put(self, request, tenant_id):
        data = validated(request, s.LegalDetailsInput)
        with svc.authorized(request, tenant_id, svc.OWNER, allow_suspended=True) as (
            tenant,
            _,
            actor,
        ):
            svc.check_revision(tenant, revision(request))
            row = svc.change_legal_details(tenant, actor, data)
            return with_revision(s.LegalDetailsOutput(row).data, tenant)


class SettingsView(PrivateView):
    @schema(s.SettingsOutput)
    def get(self, request, tenant_id):
        tenant, _ = svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        return with_revision(self.payload(svc.location_for(tenant)), tenant)

    @schema(s.SettingsOutput, s.TimezoneInput, version=True)
    def put(self, request, tenant_id):
        data = validated(request, s.TimezoneInput)
        with svc.authorized(request, tenant_id, svc.OWNER) as (tenant, _, actor):
            svc.check_revision(tenant, revision(request))
            location = svc.change_timezone(tenant, actor, data["operational_timezone"])
            return with_revision(self.payload(location), tenant)

    def payload(self, location):
        return s.SettingsOutput(
            {
                "operational_timezone": location.operational_timezone if location else None,
                "timezone_source": location.timezone_source if location else None,
            }
        ).data


class Lifecycle(PrivateView):
    command = ""

    @schema(s.TenantDetail, s.Empty, version=True)
    def post(self, request, tenant_id):
        validated(request, s.Empty)
        with svc.authorized(
            request, tenant_id, svc.OWNER, allow_suspended=self.command == "archive"
        ) as (tenant, member, actor):
            svc.check_revision(tenant, revision(request))
            if self.command == "archive":
                svc.archive(tenant, actor)
            else:
                svc.registration(tenant, actor, self.command)
            return with_revision(detail(tenant, member), tenant)


class Members(PageView):
    query_fields = ("cursor", "role", "status")

    @schema(s.MemberOutput(many=True), query=(CURSOR, ROLE, STATUS))
    def get(self, request, tenant_id):
        parameters = query_params(request, "cursor", "role", "status")
        tenant, member = svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        rows = svc.scoped_members(tenant, member)
        if member.role == Role.MANAGER:
            rows = rows.filter(role=Role.EMPLOYEE)
        for key, allowed in (("role", Role.values), ("status", MemberStatus.values)):
            if key in parameters:
                if parameters[key] not in allowed:
                    raise ValidationError({key: ["Invalid selection."]}, code="invalid_choice")
                rows = rows.filter(**{key: parameters[key]})
        return self.page(
            rows.select_related("staff").prefetch_related("staff__professions"), s.MemberOutput
        )


class Member(PrivateView):
    @schema(s.MemberOutput)
    def get(self, request, tenant_id, member_id):
        tenant, actor = svc.workspace(request, tenant_id)
        if (
            tenant.status in (TenantStatus.SUSPENDED, TenantStatus.ARCHIVED)
            and actor.role != Role.OWNER
            and member_id != actor.pk
        ):
            svc.fail("not_found", 404)
        target, _ = svc.staff_target(tenant, actor, member_id)
        return Response(member_output(target))


class ProfessionalProfile(PrivateView):
    @schema(s.MemberOutput, s.StaffInput)
    def patch(self, request, tenant_id, member_id):
        data = validated(request, s.StaffInput)
        with svc.authorized(request, tenant_id, svc.ALL_ROLES, member_id=member_id) as (
            tenant,
            member,
            actor,
        ):
            target, profile = svc.staff_target(tenant, member, member_id, lock=True)
            changed = [key for key, value in data.items() if getattr(profile, key) != value]
            if changed:
                for key in changed:
                    setattr(profile, key, data[key])
                profile.save(update_fields=[*changed, "updated_at"])
                svc.audit(
                    tenant, actor, "staff_profile_changed", target=target.pk, fields=sorted(changed)
                )
            return Response(member_output(target))


class TeamRole(PrivateView):
    @schema(s.MemberOutput, s.RoleInput)
    def put(self, request, tenant_id, member_id):
        role = validated(request, s.RoleInput)["role"]
        with svc.authorized(request, tenant_id, svc.OWNER, member_id=member_id) as (
            tenant,
            member,
            _,
        ):
            target, _ = svc.staff_target(tenant, member, member_id, lock=True)
            svc.change_role(tenant, member, target, role)
            return Response(member_output(target))


class Professions(PrivateView):
    @schema(s.MemberOutput, s.ProfessionsInput)
    def put(self, request, tenant_id, member_id):
        slugs = validated(request, s.ProfessionsInput)["profession_slugs"]
        with svc.authorized(request, tenant_id, svc.OWNER, member_id=member_id) as (
            tenant,
            member,
            actor,
        ):
            target, profile = svc.staff_target(tenant, member, member_id, lock=True)
            svc.change_professions(tenant, actor, profile, slugs)
            return Response(member_output(target))


class Provider(PrivateView):
    @schema(s.MemberOutput, s.EligibilityInput)
    def put(self, request, tenant_id, member_id):
        enabled = validated(request, s.EligibilityInput)["enabled"]
        with svc.authorized(
            request, tenant_id, svc.OWNER, member_id=member_id, allow_suspended=not enabled
        ) as (tenant, member, _):
            target, profile = svc.staff_target(tenant, member, member_id, lock=True)
            svc.set_provider_eligibility(tenant, member, target, profile, enabled)
            return Response(member_output(target))


class Deactivate(PrivateView):
    @schema(s.MemberOutput, s.Empty)
    def post(self, request, tenant_id, member_id):
        validated(request, s.Empty)
        with svc.authorized(request, tenant_id, member_id=member_id, allow_suspended=True) as (
            tenant,
            member,
            _,
        ):
            target, profile = svc.staff_target(tenant, member, member_id, lock=True)
            if member.role == Role.MANAGER and target.role != Role.EMPLOYEE:
                svc.fail("forbidden", 403)
            svc.remove_membership(tenant, member, target, profile)
            return Response(member_output(target))


class Leave(PrivateView):
    @schema(None, s.Empty, status=204)
    def post(self, request, tenant_id):
        validated(request, s.Empty)
        with svc.authorized(request, tenant_id, svc.ALL_ROLES) as (tenant, member, _):
            target, profile = svc.staff_target(tenant, member, member.pk, lock=True)
            svc.remove_membership(tenant, member, target, profile)
        return Response(status=204)


class ManagedInvitations(PageView):
    query_fields = ("cursor", "role", "status")

    @schema(s.ManagedInvitationOutput(many=True), query=(CURSOR, ROLE, STATUS))
    def get(self, request, tenant_id):
        parameters = query_params(request, "cursor", "status", "role")
        tenant, member = svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        rows = invitations.managed_invitations(tenant, member)
        for key, model_key, allowed in (
            ("role", "requested_role", (Role.MANAGER, Role.EMPLOYEE)),
            ("status", "status", InvitationStatus.values),
        ):
            if key in parameters:
                if parameters[key] not in allowed:
                    raise ValidationError({key: ["Invalid selection."]}, code="invalid_choice")
                rows = rows.filter(**{model_key: parameters[key]})
        return self.page(with_delivery(rows), s.ManagedInvitationOutput)

    @schema(
        s.ManagedInvitationOutput(many=True), s.InvitationBatch, key=True, status=201, replay=True
    )
    def post(self, request, tenant_id):
        items = validated(request, s.InvitationBatch)["items"]
        rows, replay = invitations.create_invitations(
            request, tenant_id, idempotency_key(request), items
        )
        return Response([invitation_output(row) for row in rows], status=200 if replay else 201)


class Revoke(PrivateView):
    @schema(s.ManagedInvitationOutput, s.Empty)
    def post(self, request, tenant_id, invitation_id):
        validated(request, s.Empty)
        return Response(
            invitation_output(
                invitations.manage_invitation(request, tenant_id, invitation_id, "revoke")
            )
        )


class Resend(PrivateView):
    @schema(s.ManagedInvitationOutput, s.Empty, key=True)
    def post(self, request, tenant_id, invitation_id):
        validated(request, s.Empty)
        row = invitations.manage_invitation(
            request, tenant_id, invitation_id, "resend", idempotency_key(request)
        )
        return Response(invitation_output(row))


class PersonalInvitations(PageView):
    query_fields = ("cursor",)

    @schema(s.PersonalInvitationOutput(many=True), query=(CURSOR,))
    @transaction.atomic
    def get(self, request):
        query_params(request, "cursor")
        return self.page(invitations.personal_invitations(request.user), s.PersonalInvitationOutput)


class Accept(PrivateView):
    @schema(s.MemberOutput, s.Empty)
    def post(self, request, invitation_id):
        validated(request, s.Empty)
        return Response(member_output(invitations.consent(request, invitation_id, accept=True)))


class Decline(PrivateView):
    @schema(None, s.Empty, status=204)
    def post(self, request, invitation_id):
        validated(request, s.Empty)
        invitations.consent(request, invitation_id, accept=False)
        return Response(status=204)


class UploadView(PrivateView):
    upload_method = ""

    def dispatch(self, request, *args, **kwargs):
        # Django's CSRF middleware can parse multipart POST before DRF.
        # Bound the declared body before either parser touches it.
        if request.method == self.upload_method and request.content_type == "multipart/form-data":
            length = request.META.get("CONTENT_LENGTH", "")
            if not isinstance(length, str) or not length.isascii() or not length.isdecimal():
                return JsonResponse(
                    error_body("parse_error", variant="multipart_length"),
                    status=400,
                    headers={"Cache-Control": "no-store"},
                )
            if len(length) > 9 or int(length) > media.MAX_MULTIPART_BYTES:
                return JsonResponse(
                    error_body("request_too_large", variant="upload_too_large"),
                    status=413,
                    headers={"Cache-Control": "no-store"},
                )
        return super().dispatch(request, *args, **kwargs)


class Images(UploadView):
    parser_classes = (BoundedMultipart,)
    upload_method = "POST"

    @schema(s.ImageOutput(many=True))
    def get(self, request, tenant_id):
        tenant, _ = svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        return with_revision([image_output(image) for image in images_for(tenant)], tenant)

    @schema(
        s.ImageOutput,
        {"multipart/form-data": s.UploadInput},
        version=True,
        key=True,
        status=201,
        replay=True,
    )
    def post(self, request, tenant_id):
        svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        image, replay, current = media.publish_image(
            request,
            tenant_id,
            revision(request),
            idempotency_key(request),
            validated(request, s.UploadInput)["image"],
        )
        return with_revision(image_output(image), current, 200 if replay else 201)


class ImageItem(UploadView):
    parser_classes = (BoundedMultipart, TenantJSONParser)
    upload_method = "PUT"

    @schema(s.ImageOutput, {"multipart/form-data": s.UploadInput}, version=True, key=True)
    def put(self, request, tenant_id, image_id):
        svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        image, _, current = media.publish_image(
            request,
            tenant_id,
            revision(request),
            idempotency_key(request),
            validated(request, s.UploadInput)["image"],
            replace_id=image_id,
        )
        return with_revision(image_output(image), current)

    @schema(None, version=True, status=204)
    def delete(self, request, tenant_id, image_id):
        validated(request, s.Empty)
        with svc.authorized(request, tenant_id, allow_suspended=True) as (tenant, _, actor):
            svc.check_revision(tenant, revision(request))
            media.change_gallery(tenant, actor, "delete", image_id)
            return with_revision(None, tenant, 204)


class ImageOrder(PrivateView):
    @schema(s.ImageOutput(many=True), s.OrderInput, version=True)
    def put(self, request, tenant_id):
        data = validated(request, s.OrderInput)["image_ids"]
        with svc.authorized(request, tenant_id, allow_suspended=True) as (tenant, _, actor):
            svc.check_revision(tenant, revision(request))
            media.change_gallery(tenant, actor, "order", data)
            return with_revision([image_output(image) for image in images_for(tenant)], tenant)


class ImageCover(PrivateView):
    @schema(s.ImageOutput(many=True), s.CoverInput, version=True)
    def put(self, request, tenant_id):
        data = validated(request, s.CoverInput)["image_id"]
        with svc.authorized(request, tenant_id, allow_suspended=True) as (tenant, _, actor):
            svc.check_revision(tenant, revision(request))
            media.change_gallery(tenant, actor, "cover", data)
            return with_revision([image_output(image) for image in images_for(tenant)], tenant)


class ImageNegotiation(NoFormatOverride):
    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], "application/json"


class PrivateImage(PrivateView):
    content_negotiation_class = ImageNegotiation

    @schema({(200, "image/webp"): OpenApiTypes.BINARY, **ERRORS})
    def get(self, request, tenant_id, image_id):
        tenant, _ = svc.workspace(request, tenant_id, svc.OPERATORS, restricted=True)
        return media.image_response(media.image_for(tenant, image_id))


class Audit(PageView):
    query_fields = ("cursor",)

    @schema(s.AuditOutput(many=True), query=(CURSOR,))
    def get(self, request, tenant_id):
        query_params(request, "cursor")
        tenant, _ = svc.workspace(request, tenant_id, svc.OWNER)
        return self.page(tenant.audit_events.all(), s.AuditOutput)


class Directory(PageView):
    query_fields = ("lang", "cursor")

    @schema(
        s.ShowcaseCard(many=True),
        query=(OpenApiParameter("lang", str, enum=["en", "fa"]), CURSOR),
    )
    def get(self, request):
        from .showcase import card, showcase_rows

        lang = reference_locale(request, query_params(request, "lang", "cursor").get("lang"), "en")
        if lang not in ("en", "fa"):
            raise ValidationError({"lang": ["Select a supported language."]}, code="invalid_choice")
        rows = self.paginate_queryset(showcase_rows())
        response = self.get_paginated_response(
            s.ShowcaseCard([card(row, lang) for row in rows], many=True).data
        )
        response["Content-Language"] = lang
        return response


class PublicView(PrivateView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def approved(self, tenant_id):
        tenant = publishable_tenants().filter(pk=tenant_id).select_related("category").first()
        if not tenant:
            svc.fail("not_found", 404)
        return tenant


class PublicDetail(PublicView):
    query_fields = ("lang",)

    @schema(s.PublicBusiness, query=(OpenApiParameter("lang", str, enum=["en", "fa"]),))
    @transaction.atomic
    def get(self, request, tenant_id):
        lang = reference_locale(request, query_params(request, "lang").get("lang"), "en")
        if lang not in ("en", "fa"):
            raise ValidationError({"lang": ["Select a supported language."]}, code="invalid_choice")
        tenant = (
            publishable_tenants()
            .filter(pk=tenant_id)
            .select_related(
                "category",
                "location__region__country",
                "location__fallback_country",
                "location__city",
            )
            .first()
        )
        if not tenant or not hasattr(tenant, "location"):
            svc.fail("not_found", 404)
        location = tenant.location
        gallery = images_for(tenant).filter(
            tenant_id__in=publishable_tenants().values("pk"), tenant__revision=tenant.revision
        )
        professions = (
            Profession.objects.filter(
                is_active=True,
                tenant_staff_profiles__in=eligible_providers(tenant.pk),
            )
            .order_by("slug")
            .values_list("slug", flat=True)
            .distinct()
        )
        images = [image_output(image, public=True) for image in gallery]
        data = {
            **contact(tenant),
            "id": tenant.pk,
            "name": tenant.name,
            "category_slug": tenant.category.slug,
            "category_name": (tenant.category.name_fa if lang == "fa" else "")
            or tenant.category.name,
            "location": location_payload(location, public=True, language=lang),
            "images": images,
            "cover_image": next((image for image in images if image["is_cover"]), None),
            "profession_slugs": list(professions),
        }
        return Response(s.PublicBusiness(data).data, headers={"Content-Language": lang})


class PublicImage(PublicView):
    content_negotiation_class = ImageNegotiation

    @schema({(200, "image/webp"): OpenApiTypes.BINARY, **ERRORS})
    def get(self, request, tenant_id, image_id):
        tenant = self.approved(tenant_id)
        image = (
            BusinessImage.objects.filter(
                pk=image_id,
                tenant=tenant,
                tenant_id__in=publishable_tenants().values("pk"),
                media_object__tenant=tenant,
                media_object__state=MediaState.ATTACHED,
            )
            .select_related("media_object")
            .first()
        )
        if not image:
            svc.fail("not_found", 404)
        return media.image_response(image)
