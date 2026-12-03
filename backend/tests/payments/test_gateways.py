from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from apps.payments.adapters.zarinpal import ZarinPalV4Gateway
from apps.payments.configuration import Profile, synthetic_target
from apps.payments.contracts import Outcome, Start
from apps.payments.services import fits_before_initiation, fits_redirect
from django.test import override_settings

AUTHORITY = "A" + "0" * 35
CALLBACK = "https://example.invalid/returns"
TIME = datetime(2026, 12, 3, 12, tzinfo=UTC)


def test_zarinpal_v4_exact_request_and_documented_repeat_verification():
    send = Mock(
        side_effect=[
            {"data": {"code": 100, "authority": AUTHORITY}},
            {"data": {"code": 101, "ref_id": 8123, "fee": 100, "card_pan": "discarded"}},
        ]
    )
    gateway = ZarinPalV4Gateway("synthetic-merchant", send=send)
    assert gateway.initiate(Start(1_000_000, "IRR", CALLBACK, "reference")).authority == AUTHORITY
    result = gateway.verify(AUTHORITY, 1_000_000)
    assert (result.outcome, result.reference, result.fee) == (Outcome.VERIFIED, "8123", 100)
    assert (
        send.call_args_list[0].args[0] == "https://payment.zarinpal.com/pg/v4/payment/request.json"
    )
    assert send.call_args_list[0].args[1]["currency"] == "IRR"
    assert send.call_args.args[1] == {
        "merchant_id": "synthetic-merchant",
        "authority": AUTHORITY,
        "amount": 1_000_000,
    }


@pytest.mark.parametrize(
    ("payload", "outcome"),
    [
        ({"code": 101}, Outcome.UNKNOWN),
        ({"code": 100, "ref_id": "invalid"}, Outcome.UNKNOWN),
        ({"code": -50}, Outcome.MISMATCH),
        ({"code": -53}, Outcome.MISMATCH),
        ({}, Outcome.UNKNOWN),
    ],
)
def test_zarinpal_rejects_insufficient_or_mismatched_evidence(payload, outcome):
    adapter = ZarinPalV4Gateway("fixture", send=lambda *_: {"data": payload})
    result = adapter.verify(AUTHORITY, 1_000_000)
    assert result.outcome == outcome
    assert not result.reference


def test_recovery_requires_exact_bounded_merchant_side_correlation():
    rows = []
    adapter = ZarinPalV4Gateway("fixture", send=lambda *_: {"data": {"authorities": rows}})
    assert adapter.recover(CALLBACK, 1_000_000) == ""
    rows.append({"authority": AUTHORITY, "callback_url": CALLBACK + "/other", "amount": 1_000_000})
    assert adapter.recover(CALLBACK, 1_000_000) == ""
    rows.append({"authority": AUTHORITY, "callback_url": CALLBACK, "amount": 1_000_000})
    assert adapter.recover(CALLBACK, 1_000_000) == AUTHORITY
    rows.extend(rows[-1:] * 101)
    assert adapter.recover(CALLBACK, 1_000_000) == ""


def test_combined_payment_window_budget_and_exact_boundary():
    fake = Profile("fake", "a" * 64, True)
    zarinpal = Profile("zarinpal-v4", "b" * 64, False)
    hold = TIME + timedelta(minutes=12)
    start = TIME + timedelta(seconds=80)
    assert fits_before_initiation(fake, hold, start, 10)
    assert not fits_before_initiation(fake, hold, start + timedelta(microseconds=1), 10)
    assert not fits_before_initiation(zarinpal, hold, TIME, 1)
    assert fits_redirect(fake, hold, TIME + timedelta(seconds=90), hold - timedelta(seconds=30))
    assert not fits_redirect(fake, hold, TIME + timedelta(seconds=91), hold - timedelta(seconds=29))


def test_profiles_pin_principal_namespace_and_sandbox():
    first = Profile("zarinpal-v4", "a" * 64, False)
    other_merchant = Profile("zarinpal-v4", "b" * 64, False)
    sandbox = Profile("zarinpal-v4", "a" * 64, True)
    assert len({first.token, other_merchant.token, sandbox.token}) == 3
    assert len({first.namespace, other_merchant.namespace, sandbox.namespace}) == 3
    assert first.capabilities.encode(101) == 1010
    with pytest.raises(ValueError):
        first.capabilities.encode(101.0)


def test_synthetic_target_guard():
    correct = {
        "HOST": "127.0.0.1",
        "USER": "serviceflow_test_payments",
        "NAME": "serviceflow_test_payments",
    }
    with override_settings(TESTING=True, PRODUCTION=False):
        assert synthetic_target(correct)
        assert not synthetic_target({**correct, "NAME": "serviceflow"})
    with override_settings(TESTING=False, PRODUCTION=True):
        assert not synthetic_target(correct)


def test_configuration_rejects_forged_provider_capability_and_live_fake():
    import json

    from apps.payments.configuration import load
    from django.core.exceptions import ImproperlyConfigured

    profile = {"provider": "fake", "merchant_fingerprint": "a" * 64, "sandbox": False}
    for mode, value in (("production", profile), ("test", {**profile, "payment_window": 600})):

        def val(key, default=None, value=value):
            return json.dumps({"default": value}) if key == "PAYMENTS_GATEWAY_PROFILES" else default

        with pytest.raises(ImproperlyConfigured, match="Invalid payment configuration"):
            load(SimpleNamespace(bool=val, int=val, str=val), mode=mode)
