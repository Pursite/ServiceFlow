import unicodedata

from django.db import connection

MIN_DESCRIPTION = 10
MAX_DESCRIPTION = 3_000
MAX_IMAGE_BYTES = 5 * 1024**2
MAX_BODY_BYTES = 6 * 1024**2
PAGE_SIZE = 25
DEFAULT_TIMEOUT_HOURS = 3
MAX_TIMEOUT_HOURS = 24
MAX_REPLY_BYTES = 32 * 1024

BUDGETS = {
    "submit": ((5, 30, 120), 900),
    "upload": ((3, 15, 60), 900),
    "read": ((60, 240, 1_200), 60),
    "attachment": ((30, 120, 600), 60),
}


def description(value, *, minimum=MIN_DESCRIPTION):
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if any(unicodedata.category(char) in {"Cc", "Cs"} and char not in "\n\t" for char in value):
        raise ValueError("invalid")
    if len(value) > MAX_DESCRIPTION:
        raise ValueError("max_length")
    if sum(unicodedata.category(char)[0] in "LNPS" for char in value) < minimum:
        raise ValueError("min_length")
    return value


def reply_text(value):
    normalized = description(value, minimum=1)
    if any(
        unicodedata.category(char) == "Cf" and char not in "\u200c\u200d" for char in normalized
    ):
        raise ValueError("invalid")
    return normalized


def now_db():
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]
