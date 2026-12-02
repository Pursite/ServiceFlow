from copy import copy
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from apps.notifications.contracts import ApprovedSMSTemplate, EmailMessage, SMSMessage
from apps.notifications.crypto import (
    DeliveryKeyUnavailable,
    InvalidPayload,
    decrypt_message,
    encrypt_payload,
    request_fingerprint,
    transport_payload,
)
from apps.notifications.models import NotificationDelivery

ENCRYPTION_KEYS = {"old": b"a" * 32, "new": b"b" * 32}
FINGERPRINT_KEYS = {"old": b"c" * 32, "new": b"d" * 32}


@pytest.fixture
def delivery():
    return NotificationDelivery(
        id=uuid4(),
        channel="email",
        template="confirm_email",
        locale="fa",
        correlation_id=uuid4(),
        guard_ref=uuid4(),
        provider_route="test-email",
        expires_at=datetime.now(UTC) + timedelta(minutes=3),
    )


def sealed(delivery, payload):
    envelope = encrypt_payload(delivery, payload, keys=ENCRYPTION_KEYS, key_id="old")
    delivery.envelope_version = envelope.version
    delivery.key_id = envelope.key_id
    delivery.nonce = envelope.nonce
    delivery.ciphertext = envelope.ciphertext
    return envelope


def test_unicode_multipart_round_trip_and_fresh_nonce(delivery):
    message = EmailMessage(
        delivery.id,
        "synthetic@example.invalid",
        delivery.template,
        "fa",
        "ServiceFlow",
        "کد تأیید 012345",
        '<p dir="rtl">کد تأیید</p>',
    )
    payload = transport_payload(message)
    first = sealed(delivery, payload)
    second = sealed(delivery, payload)
    assert len(first.nonce) == 12 and first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext and b"012345" not in second.ciphertext
    assert decrypt_message(delivery, keys=ENCRYPTION_KEYS) == message
    assert "012345" not in repr(message) and "synthetic@" not in repr(message)


def test_approved_sms_round_trip(delivery):
    delivery.channel, delivery.template, delivery.provider_route = "sms", "phone_login", "fake-sms"
    message = SMSMessage(
        delivery.id,
        "+12025550123",
        delivery.template,
        "fa",
        approved_template=ApprovedSMSTemplate("login-fa-v1", (("code", "012345"),)),
    )
    sealed(delivery, transport_payload(message))
    assert decrypt_message(delivery, keys=ENCRYPTION_KEYS) == message
    assert "012345" not in repr(message)


def test_missing_old_key_defers_but_wrong_bytes_under_known_id_are_invalid(delivery):
    sealed(
        delivery,
        {
            "recipient": "synthetic@example.invalid",
            "subject": "ServiceFlow",
            "text": "synthetic 012345",
            "html": "<p>synthetic</p>",
        },
    )
    with pytest.raises(DeliveryKeyUnavailable, match="key is unavailable"):
        decrypt_message(delivery, keys={"new": ENCRYPTION_KEYS["new"]})
    with pytest.raises(InvalidPayload, match="payload is invalid"):
        decrypt_message(delivery, keys={"old": ENCRYPTION_KEYS["new"]})
    assert decrypt_message(delivery, keys=ENCRYPTION_KEYS).text == "synthetic 012345"


@pytest.mark.parametrize(
    "field", ["id", "locale", "guard_ref", "expires_at", "provider_route", "ciphertext", "nonce"]
)
def test_tampering_fails_closed(delivery, field):
    sealed(
        delivery,
        {
            "recipient": "synthetic@example.invalid",
            "subject": "ServiceFlow",
            "text": "synthetic",
            "html": "<p>synthetic</p>",
        },
    )
    modified = copy(delivery)
    replacement = {
        "id": uuid4(),
        "locale": "en",
        "guard_ref": uuid4(),
        "expires_at": delivery.expires_at + timedelta(seconds=1),
        "provider_route": "foreign",
        "ciphertext": bytes([delivery.ciphertext[0] ^ 1]) + delivery.ciphertext[1:],
        "nonce": b"invalid",
    }
    setattr(modified, field, replacement[field])
    with pytest.raises(InvalidPayload):
        decrypt_message(modified, keys=ENCRYPTION_KEYS)


def test_authenticated_malformed_payload_is_invalid(delivery):
    sealed(
        delivery,
        {
            "recipient": "synthetic@example.invalid",
            "subject": "bad\nheader",
            "text": "synthetic",
            "html": "<p>synthetic</p>",
        },
    )
    with pytest.raises(InvalidPayload) as failure:
        decrypt_message(delivery, keys=ENCRYPTION_KEYS)
    assert "synthetic" not in str(failure.value)


def test_fingerprint_differs_for_recipient_rendered_content_and_approved_variables(delivery):
    payload = {
        "recipient": "+12025550123",
        "text": None,
        "approved": {"id": "approved", "variables": [["code", "012345"]]},
    }

    def fingerprint(body, key_id="old"):
        return request_fingerprint(delivery, body, keys=FINGERPRINT_KEYS, key_id=key_id)

    original = fingerprint(payload)
    delivery.id = uuid4()
    assert fingerprint(payload) == original
    assert fingerprint({**payload, "recipient": "+12025550124"}) != original
    assert fingerprint({**payload, "text": "different"}) != original
    assert (
        fingerprint({**payload, "approved": {"id": "approved", "variables": [["code", "543210"]]}})
        != original
    )
    assert fingerprint(payload, "new") != original
    with pytest.raises(DeliveryKeyUnavailable):
        request_fingerprint(delivery, payload, keys={}, key_id="old")


def test_v1_fingerprint_remains_byte_compatible(delivery):
    import hmac
    import json

    from apps.notifications.crypto import delivery_metadata

    payload = {"recipient": "synthetic@example.invalid", "text": "نمونه"}
    canonical = json.dumps(
        [delivery_metadata(delivery), payload],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    secret = b"v" * 32
    expected = hmac.digest(
        secret, b"serviceflow.notification.request.v1\0" + canonical, "sha256"
    ).hex()
    assert (
        request_fingerprint(delivery, payload, keys={"legacy": secret}, key_id="legacy", version=1)
        == expected
    )
