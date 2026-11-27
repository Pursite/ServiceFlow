from io import BytesIO
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.accounts.security.redemption import advance_phone_revision, lock_phone_ownership
from apps.accounts.services.authentication import ASSURANCE, NONCE
from apps.catalog.models import BusinessCategory
from apps.locations.models import City, Country, Region
from apps.notifications.adapters import ProviderUnavailable
from apps.notifications.models import NotificationDelivery
from apps.tenants import services
from apps.tenants.delivery import advance_intent
from apps.tenants.models import (
    DeliveryStatus,
    Invitation,
    InvitationDeliveryIntent,
    Membership,
    Role,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
)
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client
from django.utils import timezone
from PIL import Image

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]
API = "/api/v1/tenants/"


def account(phone=None):
    kwargs = {"phone_number": phone, "phone_verified_at": timezone.now()} if phone else {}
    return User.objects.create_user(
        email=f"{uuid4().hex}@example.invalid",
        email_verified_at=timezone.now(),
        **kwargs,
    )


def public_session(user):
    client = Client()
    client.force_login(user)
    session = client.session
    session[ASSURANCE] = "full"
    session[NONCE] = uuid4().hex
    session.save()
    return client


def write(client, method, path, body=None, *, etag=None, key=None):
    headers = {}
    if etag:
        headers["HTTP_IF_MATCH"] = etag
    if key:
        headers["HTTP_IDEMPOTENCY_KEY"] = str(key)
    return getattr(client, method)(
        API + path, body or {}, content_type="application/json", **headers
    )


def draft(client, key=None):
    response = write(client, "post", "drafts/", key=key or uuid4())
    assert response.status_code == 201, response.content
    return response.json(), response.headers["ETag"]


@pytest.fixture
def geography():
    country = Country.objects.create(code="ZZ", name="Example country")
    region = Region.objects.create(country=country, name="Example province")
    city = City.objects.create(region=region, name="Example city", timezone="Europe/Berlin")
    fallback = City.objects.create(fallback_country=country, name="Fallback city")
    category = BusinessCategory.objects.create(slug="tenant-test", name="Tenant category")
    return country, region, city, fallback, category


def setup_business(client, geography, *, mode="TEAM", fallback=False):
    country, region, city, fallback_city, category = geography
    item, etag = draft(client)
    base = item["id"] + "/"
    profile = write(
        client,
        "patch",
        base + "profile/",
        {
            "name": "An example business",
            "category_slug": category.slug,
            "description": "An independent personal-service business.",
            "contact_phone": "+12025550113",
        },
        etag=etag,
    )
    assert profile.status_code == 200, profile.content
    mode_response = write(
        client, "put", base + "mode/", {"mode": mode}, etag=profile.headers["ETag"]
    )
    assert mode_response.status_code == 200, mode_response.content
    location = write(
        client,
        "put",
        base + "location/",
        {
            "country_code": country.pk,
            "region_id": None if fallback else region.pk,
            "city_id": str(fallback_city.pk if fallback else city.pk),
            "administrative_area_text": "Central district" if fallback else "",
            "address": "1 Example Street",
        },
        etag=mode_response.headers["ETag"],
    )
    assert location.status_code == 200, location.content
    done = write(client, "post", base + "registration/complete/", etag=location.headers["ETag"])
    assert done.status_code == 200, done.content
    return done.json(), done.headers["ETag"]


def invite(client, tenant_id, phone, role, *, key=None):
    return write(
        client,
        "post",
        f"{tenant_id}/invitations/",
        {
            "items": [{"phone": phone, "role": role}],
        },
        key=key or uuid4(),
    )


def accept(client, identifier):
    return write(client, "post", f"me/invitations/{identifier}/accept/")


def test_draft_is_atomic_idempotent_and_scoped():
    actor = account()
    owner = public_session(actor)
    outsider = public_session(account())
    key = uuid4()
    item, etag = draft(owner, key)
    response = write(owner, "post", "drafts/", key=key)
    assert response.status_code == 200 and response.json()["id"] == item["id"]
    assert Membership.objects.filter(user=actor, role=Role.OWNER).count() == 1
    assert StaffProfile.objects.filter(
        membership_id=item["membership_id"], is_provider_enabled=False
    ).exists()
    assert (
        TenantAuditEvent.objects.filter(tenant_id=item["id"], event_type="draft_created").count()
        == 1
    )
    assert draft(owner)[0]["id"] != item["id"]
    assert outsider.get(API + item["id"] + "/").status_code == 404
    assert (
        write(owner, "post", item["id"] + "/registration/complete/", etag=etag).json()["error"][
            "code"
        ]
        == "registration_incomplete"
    )
    assert (
        write(owner, "put", item["id"] + "/mode/", {"mode": "TEAM"}, etag='"999"').status_code
        == 412
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Membership.objects.create(tenant_id=item["id"], user=account(), role=Role.OWNER)


@pytest.mark.parametrize("mode, fallback", [("SOLO", False), ("TEAM", True)])
def test_registration_moderation_and_public_address_without_optional_fields(
    geography, mode, fallback
):
    client = public_session(account())
    item, etag = setup_business(client, geography, mode=mode, fallback=fallback)
    tenant = Tenant.objects.get(pk=item["id"])
    assert tenant.memberships.count() == 1
    assert item["location"]["latitude"] is None and item["location"]["longitude"] is None
    assert item["location"]["administrative_area_source"] == ("provided" if fallback else "catalog")
    path = API + "public/" + item["id"] + "/"
    assert Client().get(path).status_code == 404
    submitted = write(client, "post", item["id"] + "/moderation/submit/", etag=etag)
    assert submitted.status_code == 200, submitted.content
    moderator = User.objects.create(username="moderator", is_staff=True, is_superuser=True)
    approved = services.moderate(moderator, tenant.pk, "approve", submitted.json()["revision"])
    public = Client().get(path + "?lang=fa")
    assert public.status_code == 200, public.content
    data = public.json()
    assert data["images"] == [] and data["profession_slugs"] == []
    assert data["location"]["address"] == "1 Example Street"
    assert "operational_timezone" not in data["location"]
    member = item["membership_id"]
    enabled = write(
        client, "put", f"{tenant.pk}/members/{member}/provider-eligibility/", {"enabled": True}
    )
    assert enabled.status_code == 200, enabled.content
    assert Client().get(path).status_code == 200
    edited = write(
        client,
        "put",
        f"{tenant.pk}/location/coordinates/",
        {"latitude": 0, "longitude": 0},
        etag=f'"{approved.revision}"',
    )
    assert edited.status_code == 200, edited.content
    assert edited.json()["latitude"] == "0.000000"
    assert Client().get(path).status_code == 404


def test_fallback_area_required_and_city_reparenting_keeps_accepted_address(geography):
    client = public_session(account())
    country, region, _, fallback, _ = geography
    item, etag = draft(client)
    invalid = write(
        client,
        "put",
        item["id"] + "/location/",
        {
            "country_code": country.pk,
            "city_id": str(fallback.pk),
            "address": "Example street",
        },
        etag=etag,
    )
    assert invalid.json()["error"]["code"] == "administrative_area_required"
    registered, _ = setup_business(client, geography, fallback=True)
    City.objects.filter(pk=fallback.pk).update(region=region, fallback_country=None)
    revised = client.get(API + registered["id"] + "/onboarding/").json()
    assert revised["location_needs_confirmation"]
    assert (
        client.get(API + registered["id"] + "/location/").json()["administrative_area"]
        == "Central district"
    )


def test_team_invitations_are_durable_and_accept_only_with_verified_recipient(geography, settings):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    settings.NOTIFICATIONS_DISPATCH_ENABLED = False
    owner = public_session(account())
    business, _ = setup_business(owner, geography)
    tenant = business["id"]
    phone, second = "+12025550120", "+12025550121"
    first_user = account(phone)
    pending = write(
        owner,
        "post",
        tenant + "/invitations/",
        {
            "items": [
                {"phone": phone, "role": "MANAGER"},
                {"phone": second, "role": "MANAGER"},
            ]
        },
        key=uuid4(),
    )
    assert pending.status_code == 201, pending.content
    first, another = pending.json()
    assert first["masked_destination"].endswith("20") and phone not in pending.content.decode()
    assert first["delivery_status"] == another["delivery_status"] == DeliveryStatus.AWAITING
    assert InvitationDeliveryIntent.objects.filter(invitation__tenant_id=tenant).count() == 2
    assert Membership.objects.filter(tenant_id=tenant, role=Role.MANAGER).count() == 0
    assert not NotificationDelivery.objects.filter(
        guard_ref__in=[first["id"], another["id"]]
    ).exists()
    assert (
        accept(public_session(account()), first["id"]).json()["error"]["code"]
        == "verified_phone_required"
    )
    recipient = public_session(first_user)
    assert recipient.get(API + "me/invitations/").json()["results"][0]["id"] == first["id"]
    accepted = accept(recipient, first["id"])
    assert accepted.status_code == 200, accepted.content
    member = accepted.json()
    assert member["role"] == Role.MANAGER and not member["is_provider_enabled"]
    assert accept(recipient, first["id"]).json()["id"] == member["id"]
    with transaction.atomic():
        digest = lock_phone_ownership(second)[second]
        claimant = account(second)
        advance_phone_revision(digest)
    assert accept(public_session(claimant), another["id"]).status_code == 200
    assert Membership.objects.filter(tenant_id=tenant, role=Role.MANAGER).count() == 2
    assert invite(recipient, tenant, "+12025550122", "MANAGER").status_code == 403
    assert (
        write(
            recipient,
            "put",
            f"{tenant}/members/{member['id']}/provider-eligibility/",
            {"enabled": True},
        ).status_code
        == 403
    )
    changed = write(owner, "put", f"{tenant}/members/{member['id']}/role/", {"role": "EMPLOYEE"})
    assert changed.status_code == 200
    assert accept(recipient, first["id"]).json()["error"]["code"] == "invitation_unavailable"
    assert Invitation.objects.get(pk=first["id"]).destination_phone is None


def test_resend_does_not_lose_intent_when_provider_is_unavailable(geography, settings, monkeypatch):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    settings.TENANT_INVITATION_ORIGIN = "https://service.example"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    client = public_session(account())
    item, _ = setup_business(client, geography)
    response = invite(client, item["id"], "+12025550123", "EMPLOYEE")
    assert response.status_code == 201, response.content
    invitation = Invitation.objects.get(pk=response.json()[0]["id"])
    intent = invitation.delivery_intents.get()

    def unavailable(**kwargs):
        raise ProviderUnavailable()

    monkeypatch.setattr("apps.tenants.delivery.enqueue_notification", unavailable)
    advance_intent(intent.pk)
    intent.refresh_from_db()
    assert intent.status == DeliveryStatus.AWAITING and intent.notification_id is None
    assert intent.next_check_at > timezone.now()
    response = write(
        client, "post", f"{item['id']}/invitations/{invitation.pk}/resend/", key=uuid4()
    )
    assert response.status_code == 200, response.content
    assert invitation.delivery_intents.count() == 1
    revoked = write(client, "post", f"{item['id']}/invitations/{invitation.pk}/revoke/")
    assert revoked.status_code == 200, revoked.content
    intent.refresh_from_db()
    assert intent.status == DeliveryStatus.CANCELLED


def test_private_gallery_does_not_expose_draft_or_foreign_objects(geography, settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "tenant_media": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": tmp_path},
        },
    }
    owner = public_session(account())
    outsider = public_session(account())
    item, etag = setup_business(owner, geography)
    data = BytesIO()
    Image.new("RGB", (12, 12)).save(data, format="PNG")
    image_path = API + item["id"] + "/images/"
    uploaded = owner.post(
        image_path,
        {"image": SimpleUploadedFile("business.png", data.getvalue(), content_type="image/png")},
        HTTP_IF_MATCH=etag,
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )
    assert uploaded.status_code == 201, uploaded.content
    image = uploaded.json()
    assert image["is_cover"]
    assert owner.get(image["content_url"]).status_code == 200
    assert outsider.get(image["content_url"]).status_code == 404
    assert (
        Client().get(API + f"public/{item['id']}/images/{image['id']}/content/").status_code == 404
    )
    removed = write(
        owner, "delete", f"{item['id']}/images/{image['id']}/", etag=uploaded.headers["ETag"]
    )
    assert removed.status_code == 204
    assert owner.get(image_path).json() == []


def test_deactivated_member_reuses_staff_only_after_fresh_consent(geography, settings):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    owner = public_session(account())
    phone = "+12025550140"
    recipient = public_session(account(phone))
    item, _ = setup_business(owner, geography)
    tenant = item["id"]
    initial = invite(owner, tenant, phone, "EMPLOYEE").json()[0]
    membership = accept(recipient, initial["id"]).json()
    member_path = f"{tenant}/members/{membership['id']}/"
    assert (
        write(owner, "put", member_path + "provider-eligibility/", {"enabled": True}).status_code
        == 200
    )
    assert write(owner, "post", member_path + "deactivate/").status_code == 200
    assert recipient.get(API + tenant + "/").status_code == 404
    assert accept(recipient, initial["id"]).status_code == 409
    next_invitation = invite(owner, tenant, phone, "EMPLOYEE").json()[0]
    assert recipient.get(API + tenant + "/").status_code == 404
    restored = accept(recipient, next_invitation["id"])
    assert restored.status_code == 200, restored.content
    assert restored.json()["id"] == membership["id"]
    assert not restored.json()["is_provider_enabled"]
    assert StaffProfile.objects.filter(membership_id=membership["id"]).count() == 1


def test_phone_revision_change_blocks_old_invitation_even_for_same_account(geography, settings):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    owner = public_session(account())
    number = "+12025550141"
    recipient = public_session(account(number))
    item, _ = setup_business(owner, geography)
    invitation = invite(owner, item["id"], number, "EMPLOYEE").json()[0]
    with transaction.atomic():
        advance_phone_revision(lock_phone_ownership(number)[number])
    assert recipient.get(API + "me/invitations/").json()["results"] == []
    assert accept(recipient, invitation["id"]).status_code == 404
    assert Membership.objects.filter(tenant_id=item["id"]).count() == 1


def test_expired_draft_idempotency_key_recovers_without_removing_the_first_draft():
    from datetime import timedelta

    from apps.tenants.models import TenantCommandReceipt

    browser = public_session(account())
    key = uuid4()
    first, _ = draft(browser, key)
    now = timezone.now()
    TenantCommandReceipt.objects.filter(key=key).update(
        created_at=now - timedelta(days=2),
        expires_at=now - timedelta(days=1),
    )
    second, _ = draft(browser, key)
    assert first["id"] != second["id"]
    assert Tenant.objects.filter(pk=first["id"]).exists()


def test_materialized_invitation_uses_existing_sealed_outbox_and_revocation_guard(
    geography, settings
):
    from apps.notifications.contracts import DeliveryGuardRequest, GuardDecision
    from apps.notifications.crypto import decrypt_message
    from apps.notifications.models import NotificationDedupe
    from apps.tenants.delivery import check_delivery_guard

    settings.PHONE_OWNERSHIP_HMAC_KEY = b"O" * 32
    settings.AUTH_DELIVERY_KEYS = {"invite": b"I" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "invite"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"dedupe": b"D" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "dedupe"
    settings.TENANT_INVITATION_ORIGIN = "https://service.example"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.SMS_ENABLED = True
    settings.SMS_PROVIDER = "fake"
    client = public_session(account())
    item, _ = setup_business(client, geography)
    phone = "+12025550155"
    response = invite(client, item["id"], phone, "EMPLOYEE")
    invitation = Invitation.objects.get(pk=response.json()[0]["id"])
    intent = invitation.delivery_intents.get()
    advance_intent(intent.pk)
    intent.refresh_from_db()
    assert intent.status == DeliveryStatus.QUEUED
    delivery = NotificationDelivery.objects.get(pk=intent.notification_id)
    assert delivery.template == "business_invitation_register"
    assert delivery.guard_ref == invitation.pk and delivery.expires_at <= invitation.expires_at
    assert NotificationDedupe.objects.get(pk=delivery.pk).delivery_id == delivery.pk
    message = decrypt_message(delivery, keys=settings.AUTH_DELIVERY_KEYS)
    assert message.destination == phone and "https://service.example/signup" in message.text
    request = DeliveryGuardRequest(
        delivery.pk, invitation.pk, delivery.channel, delivery.expires_at, phone
    )
    assert check_delivery_guard(request) == GuardDecision.SEND
    assert (
        write(client, "post", f"{item['id']}/invitations/{invitation.pk}/revoke/").status_code
        == 200
    )
    assert check_delivery_guard(request) == GuardDecision.CANCEL
