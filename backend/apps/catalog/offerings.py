"""Transactional commands for provider-owned service offerings."""

import hashlib
import json

from apps.accounts.services.authentication import public_user
from apps.common.api_messages import VARIANTS
from apps.tenants import medical
from apps.tenants import services as tenants
from apps.tenants.models import MemberStatus, StaffProfile

from .models import MEDICAL_CATEGORY, Service, ServiceKind, ServiceTemplate, StaffService
from .money import PRICE_UNIT, parse_price

TEXT_FIELDS = ("name", "name_fa", "description", "description_fa")


def workspace(request, tenant_id, roles=tenants.ALL_ROLES):
    return tenants.workspace(request, tenant_id, roles, restricted=True)


def commercial_amount(fields):
    if fields.pop("price_unit", None) != PRICE_UNIT:
        tenants.fail("invalid_price_unit", 400)
    try:
        fields["price_tomans"] = parse_price(fields.get("price_tomans"))
    except ValueError:
        tenants.fail("invalid_toman_price", 400)


def audit(tenant, actor, event, offering, **metadata):
    tenants.audit(
        tenant,
        actor,
        event,
        target=offering.pk,
        service_id=str(offering.service_id),
        provider_id=str(offering.staff_profile_id),
        **metadata,
    )


def create(request, tenant_id, key, kind, data):
    with tenants.authorized(request, tenant_id, tenants.ALL_ROLES) as (tenant, member, actor):
        profile = StaffProfile.objects.select_for_update().get(membership=member)
        return create_locked(tenant, profile, actor, key, kind, data)


def validate_market_offering(tenant, profile, template, *, active):
    is_medical = tenant.category_id and tenant.category.slug == MEDICAL_CATEGORY
    if not is_medical:
        if template and (
            template.is_medical_appointment
            or template.business_categories.filter(slug=MEDICAL_CATEGORY).exists()
        ):
            tenants.fail("template_unavailable")
        return
    specialties = medical.matching_provider_specialties(tenant, profile)
    if template and (
        not template.is_active
        or not template.is_medical_appointment
        or not template.business_categories.filter(slug=MEDICAL_CATEGORY, is_active=True).exists()
        or not specialties.filter(service_templates=template).exists()
    ):
        tenants.fail("template_unavailable")
    if active and not specialties.exists():
        tenants.fail("medical_specialty_required")


def create_locked(tenant, profile, actor, key, kind, data):
    """Create an offering after the caller has authorized and locked its owners."""
    fingerprint = hashlib.sha256(
        json.dumps([kind, data], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    existing = (
        StaffService.objects.select_related("service__template", "staff_profile__membership")
        .filter(tenant=tenant, staff_profile=profile, creation_key=key)
        .first()
    )
    if existing:
        if existing.creation_fingerprint != fingerprint:
            tenants.fail("idempotency_conflict")
        existing.tenant = tenant
        return existing, True

    fields = data.copy()
    if "price_amount" in fields:
        tenants.fail("invalid_price_unit", 400)
    commercial_amount(fields)
    if kind == ServiceKind.TEMPLATE:
        template = (
            ServiceTemplate.objects.select_for_update(no_key=True)
            .filter(slug=fields.pop("template_slug"), is_active=True)
            .first()
        )
        if template is None:
            tenants.fail("template_unavailable")
        validate_market_offering(tenant, profile, template, active=fields["is_active"])
        service, _ = Service.objects.get_or_create(
            tenant=tenant,
            template=template,
            defaults={
                "kind": kind,
                **{field: getattr(template, field) for field in TEXT_FIELDS},
            },
        )
        if StaffService.objects.filter(staff_profile=profile, service=service).exists():
            tenants.fail("offering_exists")
    else:
        validate_market_offering(tenant, profile, None, active=fields["is_active"])
        text = {key: fields.pop(key) for key in TEXT_FIELDS}
        service = Service.objects.create(tenant=tenant, kind=kind, **text)
    offering = StaffService.objects.create(
        tenant=tenant,
        staff_profile=profile,
        service=service,
        definition_kind=kind,
        creation_key=key,
        creation_fingerprint=fingerprint,
        **fields,
    )
    audit(
        tenant,
        actor,
        "service_offering_created",
        offering,
        kind=kind,
        price_tomans=str(offering.price_tomans),
        price_unit=PRICE_UNIT,
    )
    return offering, False


def _apply_text(offering, definition, data):
    text = {key: data.pop(key) for key in TEXT_FIELDS if key in data}
    if offering.definition_kind == ServiceKind.TEMPLATE:
        if text.get("name") == "":
            tenants.fail(
                "validation_error",
                400,
                fields={"name": [{"code": "blank", "message": VARIANTS["template_name_blank"]}]},
            )
        data.update({f"{key}_override": value for key, value in text.items()})
        return []
    if "name" in text and not text["name"]:
        tenants.fail(
            "validation_error",
            400,
            fields={"name": [{"code": "required", "message": VARIANTS["custom_name_required"]}]},
        )
    changed = _set_changed(definition, {key: value or "" for key, value in text.items()})
    if changed:
        definition.save(update_fields=[*changed, "updated_at"])
    return changed


def _set_changed(record, fields):
    changed = []
    for key, value in fields.items():
        if getattr(record, key) != value:
            setattr(record, key, value)
            changed.append(key)
    return changed


def _commercial_changes(offering, data):
    changes = {
        field: {"previous": getattr(offering, field), "current": value}
        for field, value in data.items()
        if field
        in {"duration_minutes", "buffer_before_minutes", "buffer_after_minutes", "is_active"}
        and getattr(offering, field) != value
    }
    amount = data.get("price_tomans")
    if amount is not None and offering.price_tomans != amount:
        changes["price_tomans"] = {
            "previous": str(offering.price_tomans),
            "current": str(amount),
            "price_unit": PRICE_UNIT,
        }
    return changes


def update(request, tenant_id, offering_id, revision, data, *, provider_id=None, activation=False):
    allowed = {"price_tomans", "price_unit", "duration_minutes"}
    if activation:
        allowed = {"is_active"} if provider_id is None else set()
    elif provider_id is None:
        allowed.update((*TEXT_FIELDS, "buffer_before_minutes", "buffer_after_minutes"))
    if not data or data.keys() - allowed:
        tenants.fail("validation_error", 400)
    roles = tenants.OWNER if provider_id else tenants.ALL_ROLES
    with tenants.authorized(request, tenant_id, roles, member_id=provider_id) as (
        tenant,
        member,
        actor,
    ):
        if provider_id:
            target, profile = tenants.staff_target(tenant, member, provider_id, lock=True)
            if target.pk == member.pk:
                tenants.fail("forbidden", 403)
            if target.status != MemberStatus.ACTIVE or not public_user(target.user):
                tenants.fail("invalid_transition")
        else:
            profile = StaffProfile.objects.select_for_update().get(membership=member)

        scoped = StaffService.objects.filter(tenant=tenant, staff_profile=profile, pk=offering_id)
        definition_id = scoped.values_list("service_id", flat=True).first()
        if definition_id is None:
            tenants.fail("not_found", 404)
        definition = Service.objects.select_for_update().get(tenant=tenant, pk=definition_id)
        offering = scoped.select_for_update().get()
        offering.service = definition
        offering.tenant = tenant
        tenants.check_revision(offering, revision)

        fields = data.copy()
        if "price_tomans" in fields or "price_unit" in fields:
            commercial_amount(fields)
        if fields.get("is_active"):
            validate_market_offering(tenant, profile, definition.template, active=True)
        changes = _commercial_changes(offering, fields)
        definition_fields = _apply_text(offering, definition, fields)
        changed = _set_changed(offering, fields)
        if changed or definition_fields:
            offering.revision += 1
            offering.save(update_fields=[*changed, "revision", "updated_at"])
            event = "service_offering_updated"
            if provider_id:
                event = "service_offering_owner_override"
            elif activation:
                event = "service_offering_activation"
            audit(
                tenant,
                actor,
                event,
                offering,
                changes=changes,
                fields=sorted([*changed, *definition_fields]),
            )
        return offering
