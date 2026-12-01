"""Exact, whole-toman offering prices."""

import re

from apps.common.iran_identifiers import DIGITS

from .models import MAX_PRICE_TOMANS

PRICE_UNIT = "TOMAN"
PRICE_PATTERN = re.compile(r"(?:0|[1-9][0-9]{0,8})", re.ASCII)


def parse_price(value):
    if not isinstance(value, str):
        raise ValueError("Invalid toman price.")
    value = value.translate(DIGITS)
    if not PRICE_PATTERN.fullmatch(value):
        raise ValueError("Invalid toman price.")
    amount = int(value)
    if amount > MAX_PRICE_TOMANS:
        raise ValueError("Invalid toman price.")
    return amount
