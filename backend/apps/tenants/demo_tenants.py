"""Development-only fixture provisioning through the tenant domain operations."""

import hashlib
import json
from pathlib import Path
from secrets import token_urlsafe

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.models import OwnerIdentity, User
from apps.accounts.services import owner_identity
from apps.accounts.services.authentication import public_user
from apps.catalog import offerings
from apps.catalog.api.offering_serializers import CreateCustom
from apps.catalog.models import BusinessCategory, Service, ServiceKind, StaffService
from apps.locations.selectors import active_cities

from . import medical, serializers, services
from .demo_ids import DEMO_IDS, demo_id, demos_enabled
from .models import (
    Membership,
    Mode,
    Role,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
    TenantStatus,
)

MANIFEST = Path(__file__).parent / "data" / "demo_tenants.json"
DEMO_OWNER = "landing-fixture@serviceflow.invalid"
MARKER = "DEMOONLY00"


def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def validated(serializer, payload):
    form = serializer(data=payload)
    if not form.is_valid():
        raise CommandError(f"Invalid demo {serializer.__name__} fields: {', '.join(form.errors)}")
    return dict(form.validated_data)


def verify_target(host, port, database, role):
    if not demos_enabled() or settings.OWNER_IDENTITY_COLLECTION_ENABLED:
        raise CommandError(
            "Demo provisioning requires development demo mode and disabled identity collection."
        )
    if host not in {"127.0.0.1", "::1"} or connection.vendor != "postgresql":
        raise CommandError("Demo provisioning requires loopback PostgreSQL.")
    if connected_identity() != (host, port, database, role, role):
        raise CommandError(
            "Connected database identity does not match the requested development target."
        )


def connected_identity():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT host(inet_server_addr()), inet_server_port(), current_database(), "
            "session_user, current_user"
        )
        return cursor.fetchone()


def prepare(rows):
    if set(DEMO_IDS.values()) != {row["key"] for row in rows} or len(rows) != len(DEMO_IDS):
        raise CommandError("The demo manifest must contain exactly the reserved keys.")
    for row in rows:
        if row["cover"] != f"{row['key']}.webp":
            raise CommandError("Unexpected demo cover.")
        if not BusinessCategory.objects.filter(slug=row["category"], is_active=True).exists():
            raise CommandError(f"Unavailable category for {row['key']}.")
        city = (
            active_cities()
            .filter(iran_source_id=row["city"], region__iran_source_id=row["province"])
            .first()
        )
        if not city:
            raise CommandError(f"Unavailable geographic reference for {row['key']}.")
        profile = validated(
            serializers.ProfileInput,
            {
                "name": row["name"],
                "description": row["description"],
                "category_slug": row["category"],
            },
        )
        location = validated(
            serializers.LocationInput,
            {
                "region_id": city.region_id,
                "city_id": str(city.pk),
                "address": row["address"],
                "postal_code": "0000000000",
                "has_building_number": False,
            },
        )
        yield row, profile, location, validated(CreateCustom, row["offering"])


def get_reviewer(reviewer_id, *, lock=False):
    users = User.objects.select_for_update() if lock else User.objects
    reviewer = users.filter(pk=reviewer_id).first()
    if (
        not reviewer
        or not owner_identity.reviewer_allowed(reviewer)
        or not reviewer.has_perm("tenants.moderate_tenant")
    ):
        raise CommandError("An active local reviewer with both review permissions is required.")
    return reviewer


def verified_records(owner, tenant):
    if not owner or tenant.memberships.exclude(user=owner, role=Role.OWNER).exists():
        raise CommandError("Unexpected demo ownership or membership.")
    member = tenant.memberships.get(user=owner, role=Role.OWNER)
    profile = StaffProfile.objects.get(membership=member)
    staff_service = StaffService.objects.get(tenant=tenant, staff_profile=profile)
    if (
        tenant.invitations.exists()
        or tenant.images.exists()
        or tenant.tenantmediaobject_set.exists()
        or tenant.tenantcommandreceipt_set.exists()
        or profile.staffprofession_set.exists()
        or Service.objects.filter(tenant=tenant).count() != 1
        or StaffService.objects.filter(tenant=tenant).count() != 1
        or staff_service.creation_key != demo_id(DEMO_IDS[tenant.pk] + ":offering")
    ):
        raise CommandError("Unexpected dependencies in the demo graph.")
    return member, profile, staff_service


def fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def prepare_existing(owner, existing, issued):
    if not existing and not owner:
        return
    if not owner or (existing and set(existing) != set(DEMO_IDS)):
        raise CommandError("The reserved demo namespace is partially populated.")
    identity = OwnerIdentity.objects.filter(
        user=owner, status=OwnerIdentity.Status.APPROVED
    ).first()
    if (
        not identity
        or owner_identity.decrypt_value(identity) != MARKER
        or owner.email != DEMO_OWNER
        or not public_user(owner)
        or owner.email_verified_at
        or owner.phone_number
        or owner.tenant_memberships.exclude(tenant_id__in=DEMO_IDS).exists()
    ):
        raise CommandError("The reserved account does not match the demo identity.")
    for row, *_ in issued if existing else ():
        tenant = existing[demo_id(row["key"])]
        _, _, offering = verified_records(owner, tenant)
        audit = (
            tenant.audit_events.filter(
                event_type__in=("demo_provisioned", "demo_market_refreshed", "demo_archived")
            )
            .order_by("-created_at", "-pk")
            .first()
        )
        if not audit or audit.metadata != {
            "manifest": fingerprint(row),
            "revision": tenant.revision,
            "offering_revision": offering.revision,
        }:
            raise CommandError("A demo fixture has changed since provisioning.")


def create_demo(owner, reviewer, row, profile_data, address, offering_data):
    tenant = Tenant.objects.create(pk=demo_id(row["key"]))
    member = Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
    profile = StaffProfile.objects.create(membership=member, display_name="ServiceFlow Studio")
    services.change_profile(tenant, member, owner, profile_data)
    services.change_mode(tenant, owner, Mode.SOLO)
    services.change_location(tenant, owner, address)
    services.change_legal_details(
        tenant, owner, validated(serializers.LegalDetailsInput, {"legal_type": "NATURAL_PERSON"})
    )
    services.registration(tenant, owner, "complete")
    services.set_provider_eligibility(tenant, member, member, profile, True)
    offering, _ = offerings.create_locked(
        tenant,
        profile,
        owner,
        str(demo_id(row["key"] + ":offering")),
        ServiceKind.CUSTOM,
        offering_data,
    )
    services.registration(tenant, owner, "submit")
    services.moderate(reviewer, tenant.pk, "approve", tenant.revision)
    tenant.refresh_from_db()
    TenantAuditEvent.objects.create(
        tenant=tenant,
        actor=reviewer,
        event_type="demo_provisioned",
        metadata={
            "manifest": fingerprint(row),
            "revision": tenant.revision,
            "offering_revision": offering.revision,
        },
    )


def archive_demos(owner, existing, issued):
    changed = 0
    for row, *_ in issued:
        tenant = existing.get(demo_id(row["key"]))
        if tenant is None or tenant.status == TenantStatus.ARCHIVED:
            continue
        _, _, offering = verified_records(owner, tenant)
        services.archive(tenant, owner)
        services.audit(
            tenant,
            owner,
            "demo_archived",
            manifest=fingerprint(row),
            revision=tenant.revision,
            offering_revision=offering.revision,
        )
        changed += 1
    return changed


def execute(options):
    verify_target(*(options[f"expect_{part}"] for part in ("host", "port", "database", "role")))
    return apply_plan(options)


@transaction.atomic
def apply_plan(options):
    if options["apply"]:
        medical.lock_catalog_policy()
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [5298402201927])
    rows = manifest()
    issued = list(prepare(rows))
    if not options["cleanup"]:
        owner_identity.key_for(settings.OWNER_IDENTITY_ACTIVE_KEY_ID)
        reviewer = get_reviewer(options["reviewer_id"], lock=options["apply"])
    users = User.objects
    tenants = Tenant.objects
    if options["apply"]:
        users = users.select_for_update()
        tenants = tenants.select_for_update()
    owner = users.filter(email__iexact=DEMO_OWNER).first()
    existing = tenants.in_bulk(DEMO_IDS)
    prepare_existing(owner, existing, issued)
    if not options["apply"]:
        action = "archive" if options["cleanup"] else "verify" if existing else "create"
        return f"Dry run: would {action} {len(existing) if options['cleanup'] else len(issued)} demo tenants."
    if options["cleanup"]:
        return f"Archived {archive_demos(owner, existing, issued)} demo tenants."
    if existing:
        return f"Verified {len(existing)} existing demo tenants. No writes needed."
    if owner is None:
        owner = User.objects.create_user(
            email=DEMO_OWNER,
            password=token_urlsafe(48),
            first_name="ServiceFlow",
            last_name="Demo",
        )
    if not public_user(owner):
        raise CommandError("The demo owner is ineligible under the normal Accounts rules.")
    if not OwnerIdentity.objects.filter(user=owner).exists():
        identity = OwnerIdentity.objects.create(
            user=owner,
            submitted_at=timezone.now(),
            **owner_identity.encrypt_value(owner.pk, MARKER),
        )
        owner_identity.review(reviewer, owner.pk, identity.revision, "approve")
    for arguments in issued:
        create_demo(owner, reviewer, *arguments)
    return f"Created and approved {len(issued)} demo tenants."
