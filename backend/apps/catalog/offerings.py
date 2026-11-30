"""Transactional commands for provider-owned service offerings."""

import hashlib
import json

from apps.accounts.services.authentication import public_user
from apps.common.api_messages import VARIANTS
from apps.tenants import services as tenants
from apps.tenants.models import MemberStatus, StaffProfile

from .currency import MINOR_UNITS, format_price, parse_price, valid_config
from .models import Service, ServiceKind, ServiceTemplate, StaffService

TEXT_FIELDS = ("name", "name_fa", "description", "description_fa")


def workspace(request, tenant_id, roles=tenants.ALL_ROLES):
    return tenants.workspace(request, tenant_id, roles, restricted=True)


def configuration(tenant, member):
    return {
        "currency": (
            {
                "code": tenant.service_currency_code,
                "minor_units": tenant.service_currency_minor_units,
            }
            if tenant.service_currency_code is not None
            else None
        ),
        "locked": StaffService.objects.filter(tenant=tenant).exists(),
        "revision": tenant.revision,
        "supported_currencies": (
            [{"code": code, "minor_units": units} for code, units in MINOR_UNITS.items()]
            if member.role in tenants.OWNER
            else []
        ),
    }


def configure_currency(request, tenant_id, revision, code):
    with tenants.authorized(request, tenant_id, tenants.OWNER) as (tenant, member, actor):
        tenants.check_revision(tenant, revision)
        set_currency(tenant, actor, code)
        return configuration(tenant, member)


def set_currency(tenant, actor, code):
    previous = tenant.service_currency_code
    if previous != code or tenant.service_currency_minor_units != MINOR_UNITS[code]:
        if StaffService.objects.filter(tenant=tenant).exists():
            tenants.fail("currency_locked")
        tenant.service_currency_code = code
        tenant.service_currency_minor_units = MINOR_UNITS[code]
        tenants.save_workspace(
            tenant, actor, "service_currency_changed", previous=previous, current=code
        )


def commercial_amount(tenant, price):
    if not valid_config(tenant):
        tenants.fail("service_currency_required")
    try:
        return parse_price(price, tenant.service_currency_minor_units)
    except ValueError as error:
        tenants.fail(
            "validation_error",
            400,
            fields={"price_amount": [{"code": "invalid_price", "message": str(error)}]},
        )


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
    expected_currency = fields.pop("currency")
    if not valid_config(tenant):
        tenants.fail("service_currency_required")
    if expected_currency != tenant.service_currency_code:
        tenants.fail("currency_changed")
    fields["price_minor_units"] = commercial_amount(tenant, fields.pop("price_amount"))
    if kind == ServiceKind.TEMPLATE:
        template = (
            ServiceTemplate.objects.select_for_update(no_key=True)
            .filter(slug=fields.pop("template_slug"), is_active=True)
            .first()
        )
        if template is None:
            tenants.fail("template_unavailable")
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
    audit(tenant, actor, "service_offering_created", offering, kind=kind)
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


def _commercial_changes(tenant, offering, data):
    changes = {
        field: {"previous": getattr(offering, field), "current": value}
        for field, value in data.items()
        if field
        in {"duration_minutes", "buffer_before_minutes", "buffer_after_minutes", "is_active"}
        and getattr(offering, field) != value
    }
    amount = data.get("price_minor_units")
    if amount is not None and offering.price_minor_units != amount:
        exponent = tenant.service_currency_minor_units
        changes["price_amount"] = {
            "previous": format_price(offering.price_minor_units, exponent),
            "current": format_price(amount, exponent),
            "currency": tenant.service_currency_code,
        }
    return changes


def update(request, tenant_id, offering_id, revision, data, *, provider_id=None, activation=False):
    allowed = {"price_amount", "duration_minutes"}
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
        if "price_amount" in fields:
            fields["price_minor_units"] = commercial_amount(tenant, fields.pop("price_amount"))
        if fields.get("is_active") and not valid_config(tenant):
            tenants.fail("service_currency_required")
        changes = _commercial_changes(tenant, offering, fields)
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
                fields=sorted(
                    "price_amount" if key == "price_minor_units" else key
                    for key in [*changed, *definition_fields]
                ),
            )
        return offering
