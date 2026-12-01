from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.notifications.contracts import InvitationMessageContext, OtpMessageContext
from apps.notifications.crypto import decrypt_message, encrypt_payload, transport_payload
from apps.notifications.models import NotificationDelivery
from apps.notifications.services import _build_message, enqueue_notification
from apps.tenants import serializers as forms
from apps.tenants import services
from apps.tenants.delivery import landing_url
from apps.tenants.invitations import eligible_recipient
from apps.tenants.media import process_image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image, PngImagePlugin

API = "/api/v1/tenants/"


@pytest.mark.parametrize(
    ("postal", "building", "number", "valid"),
    [
        ("۰۱۲۳۴۵۶۷۸۹", True, "12-B", True),
        ("٠١٢٣٤٥٦٧٨٩", False, "", True),
        ("012345678", True, "18", False),
        ("01234-6789", True, "18", False),
        ("0123456789", False, "18", False),
        ("0123456789", True, "", False),
    ],
)
def test_iranian_address_contract(postal, building, number, valid):
    form = forms.LocationInput(
        data={
            "region_id": 1,
            "city_id": str(uuid4()),
            "address": "Test address",
            "postal_code": postal,
            "has_building_number": building,
            "building_number": number,
        }
    )
    assert form.is_valid() is valid, form.errors
    if valid:
        assert form.validated_data["postal_code"] == "0123456789"


def test_role_and_provider_values_cannot_be_injected_into_business_profile():
    assert not forms.ProfileInput(data={"role": "OWNER", "is_provider_enabled": True}).is_valid()
    assert not forms.RoleInput(data={"role": "OWNER"}).is_valid()
    assert not forms.EligibilityInput(data={"enabled": "true"}).is_valid()
    assert forms.EligibilityInput(data={"enabled": True}).is_valid()


def test_invitation_batch_rejects_canonical_duplicates():
    serializer = forms.InvitationBatch(
        data={
            "items": [
                {"phone": "+98 912 000 0100", "role": "MANAGER"},
                {"phone": "+989120000100", "role": "EMPLOYEE"},
            ]
        }
    )
    assert not serializer.is_valid()
    assert serializer.errors["items"][0].code == "duplicate"


def test_image_processed_as_webp_without_source_metadata():
    original = BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("private-note", "source metadata")
    Image.new("RGBA", (20, 10)).save(original, format="PNG", pnginfo=metadata)
    upload = SimpleUploadedFile("image.png", original.getvalue(), content_type="image/png")
    result, size, fingerprint = process_image(upload)
    assert size == (20, 10)
    assert len(fingerprint) == 64
    with Image.open(BytesIO(result)) as processed:
        assert processed.format == "WEBP"
        assert "private-note" not in processed.info


@pytest.mark.parametrize(
    "name, mime", [("payload.svg", "image/svg+xml"), ("fake.png", "image/jpeg")]
)
def test_image_rejects_unsupported_content(name, mime):
    with pytest.raises(services.TenantError, match="invalid_image"):
        process_image(SimpleUploadedFile(name, b"<svg/>", content_type=mime))


def test_booking_integration_fails_closed_when_bookings_is_installed(monkeypatch):
    from django.db import DatabaseError

    def unavailable():
        raise DatabaseError

    monkeypatch.setattr("apps.bookings.services.now_db", unavailable)
    with pytest.raises(services.TenantError) as error:
        services.ensure_provider_can_stop(uuid4())
    assert error.value.code == "provider_booking_check_unavailable"
    assert error.value.status == 503


def test_creation_is_auth_and_csrf_protected():
    client = Client(enforce_csrf_checks=True)
    response = client.post(API + "drafts/", {}, content_type="application/json")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    response = Client().get(API + "me/workspaces/")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "authentication_required"


@pytest.mark.parametrize("locale", ["en", "fa"])
@pytest.mark.parametrize(
    "template", ["business_invitation_sign_in", "business_invitation_register"]
)
def test_invitation_messages_use_sealed_metadata_without_an_otp(locale, template):
    from datetime import timedelta

    from django.utils import timezone

    delivery = NotificationDelivery(
        channel="sms",
        template=template,
        locale=locale,
        guard_ref=uuid4(),
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    context = InvitationMessageContext("https://service.example/app/invitations")
    message = _build_message(delivery, "+989120000100", context)
    assert context.landing_url in message.text
    keyring = {"unit": b"U" * 32}
    envelope = encrypt_payload(delivery, transport_payload(message), keys=keyring, key_id="unit")
    delivery.envelope_version, delivery.key_id = envelope.version, envelope.key_id
    delivery.nonce, delivery.ciphertext = envelope.nonce, envelope.ciphertext
    assert decrypt_message(delivery, keys=keyring) == message


def test_invitation_context_cannot_be_used_for_otp_or_without_guard():
    from datetime import timedelta

    from django.utils import timezone

    fields = {
        "channel": "sms",
        "locale": "en",
        "recipient": "+989120000100",
        "expires_at": timezone.now() + timedelta(minutes=10),
    }
    context = InvitationMessageContext("https://service.example/signup")
    with pytest.raises(ValueError, match="typed context"):
        enqueue_notification(**fields, template="phone_login", context=context)
    with pytest.raises(ValueError, match="typed context"):
        enqueue_notification(
            **fields,
            template="business_invitation_register",
            context=OtpMessageContext("123456", 5),
        )
    with pytest.raises(ValueError, match="guard"):
        enqueue_notification(**fields, template="business_invitation_register", context=context)


def test_invitations_require_current_phone_ownership_revision(monkeypatch):
    from django.utils import timezone

    monkeypatch.setattr("apps.tenants.invitations.public_user", lambda user: user is not None)
    invite = SimpleNamespace(
        bound_recipient_id=5, issued_phone_revision=2, created_at=timezone.now()
    )
    recipient = SimpleNamespace(pk=5, has_verified_phone=True, phone_verified_at=timezone.now())
    assert eligible_recipient(invite, recipient, 2)
    assert not eligible_recipient(invite, recipient, 3)
    invite.bound_recipient_id = None
    assert eligible_recipient(invite, recipient, 3)
    assert not eligible_recipient(invite, recipient, 4)


def test_invitation_links_require_a_first_party_origin(settings):
    settings.TENANT_INVITATION_ORIGIN = "https://service.example"
    assert landing_url(True) == "https://service.example/app/invitations"
    assert landing_url(False) == "https://service.example/signup"
    settings.TENANT_INVITATION_ORIGIN = "https://service.example/path?token=private"
    assert landing_url(False) is None


@pytest.mark.parametrize(
    ("guard_decision", "attempts", "state", "code"),
    [
        ("cancel", 0, "cancelled", "guard_cancelled"),
        ("awaiting_approval", 0, "cancelled", "awaiting_approval"),
        ("awaiting_approval", 1, None, "awaiting_approval"),
    ],
)
def test_invitation_worker_checks_guard_before_persisting_a_start(
    monkeypatch, guard_decision, attempts, state, code
):
    from contextlib import nullcontext
    from datetime import timedelta

    from apps.notifications import worker
    from apps.notifications.contracts import GuardDecision
    from django.utils import timezone

    delivery = SimpleNamespace(
        id=uuid4(),
        provider_route="fake",
        channel="sms",
        template="business_invitation_sign_in",
        guard_ref=uuid4(),
        expires_at=timezone.now() + timedelta(minutes=10),
        attempt_count=attempts,
    )
    called = []
    monkeypatch.setattr(worker.transaction, "atomic", nullcontext)
    monkeypatch.setattr(worker, "_claim", lambda identifier: delivery)
    monkeypatch.setattr(
        worker, "decrypt_message", lambda row, keys: SimpleNamespace(destination="+989120000100")
    )
    monkeypatch.setattr(
        worker, "_mark_started", lambda *args: pytest.fail("The guard must block submission.")
    )
    monkeypatch.setattr(worker, "_resolve_claim", lambda row, **kwargs: called.append(kwargs))

    def blocked(request):
        assert request.delivery_id == delivery.id and request.guard_ref == delivery.guard_ref
        return GuardDecision(guard_decision)

    worker.process_delivery(
        delivery.id,
        check_invitation=blocked,
        check_guard=lambda request: pytest.fail("An invitation must not use the OTP guard."),
        resolve_provider=lambda route: object(),
    )
    assert called == [{"state": state, "code": code}]


def test_multipart_length_is_bounded_before_csrf_parses_the_body():
    response = Client(enforce_csrf_checks=True).generic(
        "POST",
        API + str(uuid4()) + "/images/",
        b"small",
        content_type="multipart/form-data; boundary=unused",
        CONTENT_LENGTH=str(7 * 1024**2),
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"
