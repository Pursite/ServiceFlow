import re

import phonenumbers
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .iran_identifiers import DIGITS

IRAN_MOBILE_PATTERN = r"^\+989[0-9]{9}$"
IRAN_CONTACT_PATTERN = r"^\+98[1-9][0-9]{5,9}$"
E164_PATTERN = r"^\+[1-9][0-9]{1,14}$"


def normalize_email_address(email):
    value = email.strip()
    local, separator, domain = value.rpartition("@")
    if not separator or not local.isascii() or not domain:
        raise ValidationError("Enter a valid email address.", code="invalid")
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValidationError("Enter a valid email address.", code="invalid") from None
    normalized = f"{local.lower()}@{domain.lower()}"
    validate_email(normalized)
    if not normalized.isascii() or len(normalized) > 254:
        raise ValidationError("Enter a valid email address.", code="invalid")
    return normalized


def normalize_phone_number(phone_number):
    value = phone_number.strip()
    try:
        number = phonenumbers.parse(value, None)
    except phonenumbers.NumberParseException:
        raise ValidationError("Enter a valid international phone number.", code="invalid") from None
    canonical = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
    if (
        not value.startswith("+")
        or number.extension
        or not phonenumbers.is_valid_number(number)
        or not re.fullmatch(E164_PATTERN, canonical)
    ):
        raise ValidationError("Enter a valid international phone number.", code="invalid")
    return canonical


def _iran_phone(value, allowed_types, pattern):
    message = "Enter a valid Iranian phone number."
    if not isinstance(value, str):
        raise ValidationError(message, code="invalid_phone")
    value = value.strip().translate(DIGITS)
    if not re.fullmatch(r"[+0-9 ()-]+", value):
        raise ValidationError(message, code="invalid_phone")
    compact = re.sub(r"[ ()-]", "", value)
    if compact.startswith("0098"):
        compact = "+" + compact[2:]
    if not re.fullmatch(r"(?:\+98|0)[1-9][0-9]+", compact):
        raise ValidationError(message, code="invalid_phone")
    try:
        number = phonenumbers.parse(compact, "IR")
    except phonenumbers.NumberParseException:
        raise ValidationError(message, code="invalid_phone") from None
    canonical = phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
    if (
        not re.fullmatch(pattern, canonical)
        or not phonenumbers.is_valid_number_for_region(number, "IR")
        or phonenumbers.number_type(number) not in allowed_types
    ):
        raise ValidationError(message, code="invalid_phone")
    return canonical


def iran_mobile(value):
    return _iran_phone(value, (phonenumbers.PhoneNumberType.MOBILE,), IRAN_MOBILE_PATTERN)


def iran_business_contact(value):
    types = phonenumbers.PhoneNumberType
    return _iran_phone(value, (types.MOBILE, types.FIXED_LINE), IRAN_CONTACT_PATTERN)


def is_iran_mobile(value):
    try:
        return iran_mobile(value) == value
    except ValidationError:
        return False
