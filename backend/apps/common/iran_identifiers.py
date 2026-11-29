"""Structural checks for identifiers entered as text."""

import re

from django.views.decorators.debug import sensitive_variables

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


@sensitive_variables()
def canonical_digits(value, length):
    result = value.strip().translate(DIGITS)
    if not re.fullmatch(rf"[0-9]{{{length}}}", result):
        raise ValueError("Invalid identifier format.")
    return result


@sensitive_variables()
def national_id(value):
    result = canonical_digits(value, 10)
    remainder = (
        sum(int(digit) * weight for digit, weight in zip(result[:9], range(10, 1, -1), strict=True))
        % 11
    )
    if len(set(result)) == 1 or int(result[-1]) != (remainder if remainder < 2 else 11 - remainder):
        raise ValueError("Invalid national ID checksum.")
    return result
