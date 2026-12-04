from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.accounts.security.redemption import advance_phone_revision, lock_phone_ownership
from apps.accounts.services.authentication import ASSURANCE, NONCE
from apps.catalog.models import BusinessCategory
from apps.locations.models import City, Region
from apps.notifications import worker
from apps.notifications.contracts import (
    DeliveryGuardRequest,
    DeliveryOutcome,
    GuardDecision,
    ProviderUnavailable,
)
from apps.notifications.models import NotificationDelivery, State
from apps.tenants import services
from apps.tenants.delivery import advance_intent, check_delivery_guard
from apps.tenants.models import (
    DeliveryStatus,
    Invitation,
    InvitationDeliveryIntent,
    InvitationStatus,
    Membership,
    Role,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
    TenantStatus,
)
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.utils import timezone
from PIL import Image

from .iran_fixtures import approve_owner, iran_geography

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
    country, region, city = iran_geography()
    fallback = City.objects.create(fallback_country=country, name="Fallback city")
    category = BusinessCategory.objects.create(slug="tenant-test", name="Tenant category")
    return country, region, city, fallback, category


def prepare_business(client, geography, *, mode="TEAM", legal_details=None):
    country, region, city, _, category = geography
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
            "contact_phone": "+989120000113",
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
            "region_id": region.pk,
            "city_id": str(city.pk),
            "address": "1 Example Street",
            "postal_code": "۰۱۲۳۴۵۶۷۸۹",
            "has_building_number": False,
        },
        etag=mode_response.headers["ETag"],
    )
    assert location.status_code == 200, location.content
    legal = write(
        client,
        "put",
        base + "legal-details/",
        legal_details or {"legal_type": "NATURAL_PERSON"},
        etag=location["ETag"],
    )
    assert legal.status_code == 200, legal.content
    return item, legal["ETag"]


def setup_business(client, geography, *, mode="TEAM"):
    item, etag = prepare_business(client, geography, mode=mode)
    approve_owner(Tenant.objects.get(pk=item["id"]))
    done = write(client, "post", item["id"] + "/registration/complete/", etag=etag)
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


def review(client, tenant_id, decision="approve"):
    tenant = Tenant.objects.get(pk=tenant_id)
    submitted = write(
        client, "post", f"{tenant_id}/moderation/submit/", etag=f'"{tenant.revision}"'
    )
    assert submitted.status_code == 200, submitted.content
    moderator = User.objects.create(
        username=f"moderator-{uuid4()}", is_staff=True, is_superuser=True
    )
    with override_settings(SITE_OWNER_USER_ID=moderator.pk):
        return services.moderate(moderator, tenant_id, decision, submitted.json()["revision"])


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


@pytest.mark.parametrize("mode", ["SOLO", "TEAM"])
def test_registration_moderation_and_public_address_without_optional_fields(
    geography, mode, settings
):
    client = public_session(account())
    item, etag = setup_business(client, geography, mode=mode)
    tenant = Tenant.objects.get(pk=item["id"])
    assert tenant.memberships.count() == 1
    assert "latitude" not in item["location"] and "longitude" not in item["location"]
    assert item["location"]["postal_code"] == "0123456789"
    path = API + "public/" + item["id"] + "/"
    assert Client().get(path).status_code == 404
    submitted = write(client, "post", item["id"] + "/moderation/submit/", etag=etag)
    assert submitted.status_code == 200, submitted.content
    moderator = User.objects.create(username="moderator", is_staff=True, is_superuser=True)
    settings.SITE_OWNER_USER_ID = moderator.pk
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
    assert edited.status_code == 404
    assert Client().get(path).status_code == 200


def test_regionless_city_is_rejected_and_changed_parent_requires_reconfirmation(geography):
    client = public_session(account())
    country, region, city, fallback, _ = geography
    item, etag = draft(client)
    invalid = write(
        client,
        "put",
        item["id"] + "/location/",
        {
            "region_id": region.pk,
            "city_id": str(fallback.pk),
            "address": "Example",
            "postal_code": "0123456789",
            "has_building_number": False,
        },
        etag=etag,
    )
    assert invalid.json()["error"]["code"] == "invalid_location"
    registered, _ = setup_business(client, geography)
    alternate = Region.objects.create(country=country, name="Other province", iran_source_id=998)
    City.objects.filter(pk=city.pk).update(region=alternate)
    revised = client.get(API + registered["id"] + "/onboarding/").json()
    assert revised["location_needs_confirmation"]
    assert client.get(API + registered["id"] + "/location/").json()["region_id"] == region.pk


def test_team_invitations_are_durable_and_accept_only_with_verified_recipient(geography, settings):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    settings.NOTIFICATIONS_DISPATCH_ENABLED = False
    owner = public_session(account())
    business, _ = setup_business(owner, geography)
    tenant = business["id"]
    phone, second = "+989120000120", "+989120000121"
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
    assert first["delivery_status"] == another["delivery_status"] == "AWAITING_APPROVAL"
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
    assert recipient.get(API + "me/invitations/").json()["results"] == []
    assert accept(recipient, first["id"]).status_code == 404
    assert write(recipient, "post", f"me/invitations/{first['id']}/decline/").status_code == 404
    assert not StaffProfile.objects.filter(membership__user=first_user).exists()
    review(owner, tenant)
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
    assert invite(recipient, tenant, "+989120000122", "MANAGER").status_code == 403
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
    response = invite(client, item["id"], "+989120000123", "EMPLOYEE")
    assert response.status_code == 201, response.content
    invitation = Invitation.objects.get(pk=response.json()[0]["id"])
    intent = invitation.delivery_intents.get()

    unavailable = Mock(side_effect=ProviderUnavailable)
    monkeypatch.setattr("apps.tenants.delivery.enqueue_notification", unavailable)
    review(client, item["id"])
    advance_intent(intent.pk)
    unavailable.assert_called_once()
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
    phone = "+989120000140"
    recipient = public_session(account(phone))
    item, _ = setup_business(owner, geography)
    tenant = item["id"]
    initial = invite(owner, tenant, phone, "EMPLOYEE").json()[0]
    review(owner, tenant)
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
    number = "+989120000141"
    recipient = public_session(account(number))
    item, _ = setup_business(owner, geography)
    invitation = invite(owner, item["id"], number, "EMPLOYEE").json()[0]
    review(owner, item["id"])
    with transaction.atomic():
        advance_phone_revision(lock_phone_ownership(number)[number])
    assert recipient.get(API + "me/invitations/").json()["results"] == []
    assert accept(recipient, invitation["id"]).status_code == 404
    assert Membership.objects.filter(tenant_id=item["id"]).count() == 1


def test_expired_draft_idempotency_key_recovers_without_removing_the_first_draft():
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


@pytest.fixture
def invitation_sms(settings):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"O" * 32
    settings.AUTH_DELIVERY_KEYS = {"invite": b"I" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "invite"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"dedupe": b"D" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "dedupe"
    settings.TENANT_INVITATION_ORIGIN = "https://service.example"
    settings.NOTIFICATIONS_DISPATCH_ENABLED = True
    settings.SMS_ENABLED = True
    settings.SMS_PROVIDER = "fake"


@pytest.mark.parametrize(
    "status",
    [TenantStatus.DRAFT, TenantStatus.PENDING_REVIEW, TenantStatus.REJECTED],
)
def test_prepared_invitation_is_private_and_has_no_outbox(geography, invitation_sms, status):
    owner = public_session(account())
    item, etag = setup_business(owner, geography)
    tenant_id = item["id"]
    phone = "+989120000154"
    recipient = account(phone)
    browser = public_session(recipient)
    if status == TenantStatus.PENDING_REVIEW:
        submitted = write(owner, "post", f"{tenant_id}/moderation/submit/", etag=etag)
        assert submitted.status_code == 200, submitted.content
    elif status == TenantStatus.REJECTED:
        review(owner, tenant_id, "reject")
    created = invite(owner, tenant_id, phone, Role.EMPLOYEE)
    assert created.status_code == 201, created.content
    identifier = created.json()[0]["id"]
    intent = InvitationDeliveryIntent.objects.get(invitation_id=identifier)
    managed = owner.get(f"{API}{tenant_id}/invitations/").json()["results"]
    assert managed[0]["delivery_status"] == "AWAITING_APPROVAL"
    resent = write(owner, "post", f"{tenant_id}/invitations/{identifier}/resend/", key=uuid4())
    assert resent.status_code == 200 and resent.json()["delivery_status"] == "AWAITING_APPROVAL"
    assert InvitationDeliveryIntent.objects.filter(invitation_id=identifier).count() == 1
    advance_intent(intent.pk)
    assert not NotificationDelivery.objects.filter(guard_ref=identifier).exists()
    messages = {}
    for language in ("en", "fa"):
        browser.cookies["serviceflow_language"] = language
        listing = browser.get(API + "me/invitations/")
        assert listing.headers["Content-Language"] == language
        assert listing.json()["results"] == []
        for action in ("accept", "decline"):
            response = write(browser, "post", f"me/invitations/{identifier}/{action}/")
            assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
            assert response.headers["Content-Language"] == language
            messages[language] = response.json()["error"]["message"]
    assert messages["en"] != messages["fa"]
    assert not Membership.objects.filter(tenant_id=tenant_id, user=recipient).exists()
    assert not StaffProfile.objects.filter(membership__user=recipient).exists()


def test_materialized_invitation_uses_existing_sealed_outbox_and_revocation_guard(
    geography, invitation_sms, settings
):
    from apps.notifications.crypto import decrypt_message
    from apps.notifications.models import NotificationDedupe

    client = public_session(account())
    item, _ = setup_business(client, geography)
    phone = "+989120000155"
    response = invite(client, item["id"], phone, "EMPLOYEE")
    invitation = Invitation.objects.get(pk=response.json()[0]["id"])
    intent = invitation.delivery_intents.get()
    review(client, item["id"])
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


@pytest.mark.parametrize("withdrawal", ["edit", "suspend"])
def test_withdrawal_and_reapproval_reuse_pending_invitation_with_a_fresh_round(
    geography, invitation_sms, withdrawal
):
    owner = public_session(account())
    item, _ = setup_business(owner, geography)
    tenant_id = item["id"]
    phone = "+989120000156"
    recipient = public_session(account(phone))
    pending = invite(owner, tenant_id, phone, Role.EMPLOYEE).json()[0]
    identifier = pending["id"]
    expires_at = pending["expires_at"]
    first_member_phone = "+989120000157"
    member = public_session(account(first_member_phone))
    first = invite(owner, tenant_id, first_member_phone, Role.MANAGER).json()[0]
    tenant = review(owner, tenant_id)
    assert accept(member, first["id"]).status_code == 200
    assert recipient.get(API + "me/invitations/").json()["results"][0]["id"] == identifier
    intent = InvitationDeliveryIntent.objects.get(invitation_id=identifier)
    advance_intent(intent.pk)
    intent.refresh_from_db()
    delivery = worker._claim(intent.notification_id)
    assert delivery is not None
    if withdrawal == "edit":
        edited = write(
            owner,
            "patch",
            f"{tenant_id}/profile/",
            {"description": "Updated public description"},
            etag=f'"{tenant.revision}"',
        )
        assert edited.status_code == 200, edited.content
    else:
        moderator = User.objects.create(
            username="suspending-moderator", is_staff=True, is_superuser=True
        )
        with override_settings(SITE_OWNER_USER_ID=moderator.pk):
            tenant = services.moderate(moderator, tenant_id, "suspend", tenant.revision)

    request = DeliveryGuardRequest(
        delivery.pk, intent.invitation_id, delivery.channel, delivery.expires_at, phone
    )
    decision = check_delivery_guard(request)
    assert decision == GuardDecision.AWAITING_APPROVAL
    worker._resolve_claim(delivery, state=State.CANCELLED, code=decision)
    delivery.refresh_from_db()
    assert delivery.state == State.CANCELLED and delivery.attempt_count == 0
    past = timezone.now() - timedelta(days=2)
    NotificationDelivery.objects.filter(pk=delivery.pk).update(created_at=past, finished_at=past)
    worker.reap_expired()
    assert NotificationDelivery.objects.filter(pk=delivery.pk).exists()
    assert recipient.get(API + "me/invitations/").json()["results"] == []
    assert accept(recipient, identifier).status_code == 404
    assert write(recipient, "post", f"me/invitations/{identifier}/decline/").status_code == 404
    assert Membership.objects.filter(
        tenant_id=tenant_id, role=Role.MANAGER, status="ACTIVE"
    ).exists()
    if withdrawal == "suspend":
        with override_settings(SITE_OWNER_USER_ID=moderator.pk):
            services.moderate(moderator, tenant_id, "restore", tenant.revision)
    review(owner, tenant_id)
    visible = recipient.get(API + "me/invitations/").json()["results"]
    assert [(row["id"], row["expires_at"]) for row in visible] == [(identifier, expires_at)]
    InvitationDeliveryIntent.objects.filter(pk=intent.pk).update(next_check_at=timezone.now())
    advance_intent(intent.pk)
    advance_intent(intent.pk)
    intent.refresh_from_db()
    assert intent.delivery_round == 2 and intent.notification_id != delivery.pk
    assert NotificationDelivery.objects.filter(guard_ref=identifier).count() == 2

    second = worker._claim(intent.notification_id)
    assert second is not None
    provider = Mock(supports_idempotency=False)
    started = worker._mark_started(second, provider)
    assert started is not None
    worker._record_outcome(started, DeliveryOutcome.ACCEPTED, timezone.now())
    tenant = Tenant.objects.get(pk=tenant_id)
    edited = write(
        owner,
        "patch",
        f"{tenant_id}/profile/",
        {"description": "Another public update"},
        etag=f'"{tenant.revision}"',
    )
    assert edited.status_code == 200, edited.content
    review(owner, tenant_id)
    InvitationDeliveryIntent.objects.filter(pk=intent.pk).update(next_check_at=timezone.now())
    advance_intent(intent.pk)
    intent.refresh_from_db()
    assert intent.status == DeliveryStatus.ACCEPTED and intent.delivery_round == 2
    assert NotificationDelivery.objects.filter(guard_ref=identifier).count() == 2
    assert write(recipient, "post", f"me/invitations/{identifier}/decline/").status_code == 204
    assert Invitation.objects.get(pk=identifier).status == InvitationStatus.DECLINED


def test_expired_or_revoked_prepared_invitations_never_activate(geography, invitation_sms):
    from django.core.management import call_command

    owner = public_session(account())
    item, _ = setup_business(owner, geography)
    tenant_id = item["id"]
    phones = ["+989120000158", "+989120000159"]
    recipients = [public_session(account(phone)) for phone in phones]
    expired, revoked = [
        invite(owner, tenant_id, phone, Role.EMPLOYEE).json()[0]["id"] for phone in phones
    ]
    now = timezone.now()
    Invitation.objects.filter(pk=expired).update(
        created_at=now - timedelta(days=8), expires_at=now - timedelta(days=1)
    )
    assert write(owner, "post", f"{tenant_id}/invitations/{revoked}/revoke/").status_code == 200
    review(owner, tenant_id)
    call_command("maintain_tenants", once=True)
    assert not NotificationDelivery.objects.filter(guard_ref__in=[expired, revoked]).exists()
    for recipient, identifier in zip(recipients, (expired, revoked), strict=True):
        assert recipient.get(API + "me/invitations/").json()["results"] == []
        assert accept(recipient, identifier).status_code == 409
    assert Invitation.objects.get(pk=expired).status == InvitationStatus.EXPIRED


def test_invitation_and_image_relationships_enforce_tenant_and_recipient_scope():
    from apps.tenants.models import BusinessImage, MediaState, TenantMediaObject

    tenant = Tenant.objects.create(name="Scope test")
    outside = Tenant.objects.create(name="Outside scope")
    Membership.objects.create(tenant=outside, user=account(), role=Role.OWNER)
    inviter = Membership.objects.create(tenant=tenant, user=account(), role=Role.OWNER)
    foreign = Membership.objects.create(tenant=outside, user=account(), role=Role.EMPLOYEE)
    recipient = Membership.objects.create(tenant=tenant, user=account(), role=Role.EMPLOYEE)
    invitation = Invitation.objects.create(
        tenant=tenant,
        inviter=inviter,
        requested_role=Role.EMPLOYEE,
        destination_phone="+989120000001",
        destination_digest="a" * 64,
        expires_at=timezone.now() + timedelta(days=1),
        issued_phone_revision=1,
    )
    media = TenantMediaObject.objects.create(
        tenant=outside, storage_key="synthetic-media", state=MediaState.ATTACHED
    )

    def assert_rejected(change):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()
            with transaction.get_connection().cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    rows = Invitation.objects.filter(pk=invitation.pk)
    assert_rejected(lambda: rows.update(inviter=foreign))

    def accept_as(member, actor):
        rows.update(
            status=InvitationStatus.ACCEPTED,
            accepted_membership=member,
            consumed_by=actor,
            resolved_at=timezone.now(),
            destination_phone=None,
        )

    assert_rejected(lambda: accept_as(foreign, foreign.user))
    assert_rejected(lambda: accept_as(recipient, foreign.user))
    assert_rejected(lambda: accept_as(recipient, None))
    assert_rejected(lambda: accept_as(None, recipient.user))
    assert_rejected(
        lambda: BusinessImage.objects.create(tenant=tenant, media_object=media, position=0)
    )

    assert rows.get().status == InvitationStatus.PENDING
    accept_as(recipient, recipient.user)
    BusinessImage.objects.create(tenant=outside, media_object=media, position=0)
    with transaction.get_connection().cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
