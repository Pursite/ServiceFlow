import hmac
import json
import re
from dataclasses import dataclass
from datetime import UTC
from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.exceptions import ValidationError

from apps.common.contacts import normalize_email_address, normalize_phone_number

from .contracts import ApprovedSMSTemplate, DeliveryKeyUnavailable, EmailMessage, SMSMessage

FORMAT_VERSION = 1
FINGERPRINT_VERSION = 2
MAX_PAYLOAD_BYTES = 32768


class InvalidPayload(Exception):
    def __init__(self):
        super().__init__("The notification payload is invalid.")


@dataclass(frozen=True, repr=False)
class Envelope:
    version: int
    key_id: str
    nonce: bytes
    ciphertext: bytes


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def delivery_metadata(delivery):
    return {
        "channel": str(delivery.channel),
        "template": str(delivery.template),
        "locale": str(delivery.locale),
        "provider_route": delivery.provider_route,
        "correlation_id": str(delivery.correlation_id) if delivery.correlation_id else None,
        "guard_ref": str(delivery.guard_ref) if delivery.guard_ref else None,
        "expires_at": delivery.expires_at.astimezone(UTC).isoformat(timespec="microseconds"),
    }


def transport_payload(message):
    if isinstance(message, EmailMessage):
        return {
            "recipient": message.destination,
            "subject": message.subject,
            "text": message.text,
            "html": message.html,
        }
    if isinstance(message, SMSMessage):
        approved = message.approved_template
        return {
            "recipient": message.destination,
            "text": message.text,
            "approved": {
                "id": approved.provider_template_id,
                "variables": sorted(approved.variables),
            }
            if approved
            else None,
        }
    raise InvalidPayload()


def _key(keys, key_id):
    key = keys.get(key_id)
    if not isinstance(key, bytes) or len(key) != 32:
        raise DeliveryKeyUnavailable()
    return key


def request_fingerprint(delivery, payload, *, keys, key_id, version=FORMAT_VERSION):
    if version not in (FORMAT_VERSION, FINGERPRINT_VERSION):
        raise DeliveryKeyUnavailable()
    key = _key(keys, key_id)
    metadata = delivery_metadata(delivery)
    if version == FINGERPRINT_VERSION:
        del metadata["provider_route"]
    encoded = _canonical_json([metadata, payload])
    prefix = f"serviceflow.notification.request.v{version}\0".encode("ascii")
    return hmac.digest(key, prefix + encoded, "sha256").hex()


def _associated_data(delivery, version, key_id):
    return _canonical_json(
        [
            "serviceflow.notification.envelope",
            version,
            key_id,
            str(delivery.id),
            delivery_metadata(delivery),
        ]
    )


def encrypt_payload(delivery, payload, *, keys, key_id):
    key = _key(keys, key_id)
    data = _canonical_json(payload)
    if not data or len(data) > MAX_PAYLOAD_BYTES:
        raise InvalidPayload()
    nonce = token_bytes(12)
    ciphertext = AESGCM(key).encrypt(
        nonce, data, _associated_data(delivery, FORMAT_VERSION, key_id)
    )
    return Envelope(FORMAT_VERSION, key_id, nonce, ciphertext)


def decrypt_message(delivery, *, keys):
    # An invalid envelope takes precedence over an absent key.
    if (
        delivery.envelope_version != FORMAT_VERSION
        or not isinstance(delivery.key_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", delivery.key_id)
        or not isinstance(delivery.nonce, (bytes, memoryview))
        or len(delivery.nonce) != 12
        or not isinstance(delivery.ciphertext, (bytes, memoryview))
        or not 16 < len(delivery.ciphertext) <= MAX_PAYLOAD_BYTES + 16
    ):
        raise InvalidPayload()
    key = _key(keys, delivery.key_id)
    try:
        data = AESGCM(key).decrypt(
            bytes(delivery.nonce),
            bytes(delivery.ciphertext),
            _associated_data(delivery, delivery.envelope_version, delivery.key_id),
        )
        return _message(delivery, json.loads(data))
    except InvalidTag, ValidationError, ValueError, TypeError, KeyError, RecursionError:
        raise InvalidPayload() from None


def _message(delivery, body):
    if not isinstance(body, dict) or not isinstance(body.get("recipient"), str):
        raise InvalidPayload()
    recipient = body["recipient"]
    if not recipient or any(char in recipient for char in "\r\n\x00"):
        raise InvalidPayload()
    args = (delivery.id, recipient, delivery.template, delivery.locale)
    if delivery.channel == "email":
        if set(body) != {"recipient", "subject", "text", "html"} or not all(
            isinstance(body[field], str) and body[field] for field in ("subject", "text", "html")
        ):
            raise InvalidPayload()
        subject = body["subject"]
        if normalize_email_address(recipient) != recipient or any(
            char in subject for char in "\r\n\x00"
        ):
            raise InvalidPayload()
        return EmailMessage(*args, subject, body["text"], body["html"])
    if delivery.channel != "sms" or set(body) != {"recipient", "text", "approved"}:
        raise InvalidPayload()
    if normalize_phone_number(recipient) != recipient:
        raise InvalidPayload()
    approved = body["approved"]
    text = body["text"]
    if isinstance(text, str) and text and approved is None:
        return SMSMessage(*args, text=text)
    if (
        text is not None
        or not isinstance(approved, dict)
        or set(approved) != {"id", "variables"}
        or not isinstance(approved["id"], str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", approved["id"])
        or not isinstance(approved["variables"], list)
        or any(
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(item, str) for item in pair)
            for pair in approved["variables"]
        )
    ):
        raise InvalidPayload()
    return SMSMessage(
        *args,
        approved_template=ApprovedSMSTemplate(
            approved["id"], tuple(tuple(pair) for pair in approved["variables"])
        ),
    )
