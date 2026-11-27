"""Exact commercial amounts with a versioned, offline ISO 4217 registry."""

import json
import re
from importlib.resources import files

from django.db.models import Q

from .models import MAX_PRICE_MINOR_UNITS

REGISTRY = json.loads(
    files(__package__).joinpath("data", "iso4217.json").read_text(encoding="utf-8")
)
MINOR_UNITS = REGISTRY["minor_units"]
PRICE_PATTERN = re.compile(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,3})?", re.ASCII)


def parse_price(value, exponent):
    if not isinstance(value, str) or not PRICE_PATTERN.fullmatch(value):
        raise ValueError("Enter the amount as an unsigned decimal string.")
    whole, _, fraction = value.partition(".")
    if len(fraction) > exponent:
        raise ValueError("The amount has too many decimal places for this currency.")
    amount = int(whole + fraction.ljust(exponent, "0"))
    if amount > MAX_PRICE_MINOR_UNITS:
        raise ValueError("The amount exceeds the supported maximum.")
    return amount


def format_price(amount, exponent):
    if exponent == 0:
        return str(amount)
    whole, fraction = divmod(amount, 10**exponent)
    return f"{whole}.{fraction:0{exponent}d}"


def valid_config(tenant):
    code = tenant.service_currency_code
    return code in MINOR_UNITS and MINOR_UNITS[code] == tenant.service_currency_minor_units


def valid_config_filter(prefix):
    result = Q()
    for exponent in (0, 2, 3):
        result |= Q(
            **{
                f"{prefix}service_currency_minor_units": exponent,
                f"{prefix}service_currency_code__in": [
                    code for code, minor in MINOR_UNITS.items() if minor == exponent
                ],
            }
        )
    return result
