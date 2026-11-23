import re

import phonenumbers
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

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
