from datetime import timedelta

from django.db import connection

MAX_BALANCE = 9_000_000_000_000_000
MIN_TOP_UP = 100_000
MAX_TOP_UP = 10_000_000
MIN_BOOKING_TOTAL = 10
MAX_BOOKING_TOTAL = 4_999_999_995
RESERVATION_PERIOD = timedelta(hours=72)
COMPENSATION_PERIOD = timedelta(hours=48)
REMINDER_LEAD = timedelta(hours=6)


def now_db():
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def validate_top_up(amount):
    if type(amount) is not int or not MIN_TOP_UP <= amount <= MAX_TOP_UP:
        raise ValueError("Invalid top-up amount.")
    return amount


def rounded_percentage(total, percent):
    if type(total) is not int or not 0 <= total <= MAX_BOOKING_TOTAL:
        raise ValueError("Invalid booking total.")
    if type(percent) is not int or percent not in (10, 12):
        raise ValueError("Invalid booking percentage.")
    return 10 * ((total * percent + 999) // 1000)


def deposit_amount(total):
    amount = rounded_percentage(total, 10)
    if total < MIN_BOOKING_TOTAL or amount > total:
        raise ValueError("Booking total is outside the payable range.")
    return amount


def cancellation_amounts(total, paid):
    entitlement = rounded_percentage(total, 12)
    if type(paid) is not int or not 0 < paid <= total:
        raise ValueError("Invalid paid deposit.")
    return paid, max(0, entitlement - paid), paid > entitlement
