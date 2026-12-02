import pytest
from apps.tenants.payout import normalize_sheba
from apps.tenants.services import TenantError
from apps.wallets import policy


@pytest.mark.parametrize(
    ("total", "expected"), [(10, 10), (99, 10), (101, 20), (4_999_999_995, 500_000_000)]
)
def test_deposit_rounds_up(total, expected):
    assert policy.deposit_amount(total) == expected


@pytest.mark.parametrize("total", [False, 0, 9, -1, 4_999_999_996, 10.2])
def test_unpayable_deposits(total):
    with pytest.raises(ValueError):
        policy.deposit_amount(total)


@pytest.mark.parametrize(
    ("total", "paid", "expected"),
    [
        (83, 10, (10, 0, False)),
        (84, 10, (10, 10, False)),
        (99, 30, (30, 0, True)),
        (1_000_000, 100_000, (100_000, 20_000, False)),
    ],
)
def test_compensation_keeps_actual_deposit(total, paid, expected):
    assert policy.cancellation_amounts(total, paid) == expected


@pytest.mark.parametrize("value", [99_999, 10_000_001, 100_000.0, False, "100000"])
def test_top_up_rejects_bad_amount(value):
    with pytest.raises(ValueError):
        policy.validate_top_up(value)


def test_top_up_inclusive_per_operation_limits():
    assert policy.validate_top_up(100_000) == 100_000
    assert policy.validate_top_up(10_000_000) == 10_000_000


def synthetic_sheba(serial):
    bban = f"000{serial:019d}"
    checksum = 98 - int(bban + "182700") % 97
    return f"IR{checksum:02d}{bban}"


def test_sheba_normalization_and_checksum_only():
    value = synthetic_sheba(101)
    persian = value.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    assert normalize_sheba(f"ir {persian[2:10]} {persian[10:]}") == value
    with pytest.raises(TenantError, match="payout_sheba_invalid"):
        normalize_sheba(value[:-1] + "2")
