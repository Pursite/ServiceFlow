from datetime import UTC, datetime, timedelta
from importlib import import_module
from uuid import uuid4

import pytest

migration = import_module("apps.notifications.migrations.0002_import_legacy_delivery_history")


@pytest.fixture
def legacy_row():
    created = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
    return {
        "id": uuid4(),
        "challenge_id": uuid4(),
        "channel": "sms",
        "template": "phone_login",
        "state": "queued",
        "attempt_count": 0,
        "provider_route": "",
        "created_at": created,
        "expires_at": created + timedelta(minutes=5),
        "send_started_at": None,
        "finished_at": None,
        "outcome_code": "",
    }


@pytest.mark.parametrize(
    ("source_state", "attempts", "expected"),
    [
        ("queued", 0, "cancelled"),
        ("claimed", 0, "cancelled"),
        ("queued", 2, "unknown"),
        ("send_started", 1, "unknown"),
    ],
)
def test_live_history_is_always_terminal(legacy_row, source_state, attempts, expected):
    legacy_row.update(state=source_state, attempt_count=attempts)
    delivery, attempt = migration._history_values(legacy_row)
    assert delivery["id"] == legacy_row["id"]
    assert delivery["state"] == expected and delivery["locale"] == "und"
    assert delivery["correlation_id"] == legacy_row["challenge_id"]
    assert delivery["historical_attempt_count"] == attempts and delivery["attempt_count"] == 0
    assert delivery["finished_at"] is None and attempt is None
    assert all(
        delivery[field] is None
        for field in (
            "guard_ref",
            "ciphertext",
            "key_id",
            "nonce",
            "dispatch_token",
            "worker_token",
        )
    )


@pytest.mark.parametrize("state", ["accepted", "failed", "cancelled", "expired", "unknown"])
def test_terminal_outcome_and_timestamps_survive(legacy_row, state):
    finished = legacy_row["created_at"] + timedelta(seconds=10)
    legacy_row.update(state=state, finished_at=finished, outcome_code=state)
    delivery, attempt = migration._history_values(legacy_row)
    assert delivery["state"] == delivery["outcome_code"] == state
    assert delivery["finished_at"] == finished
    assert delivery["created_at"] == legacy_row["created_at"]
    assert delivery["expires_at"] == legacy_row["expires_at"]
    assert attempt is None


def test_attempt_preserves_only_known_start(legacy_row):
    started = legacy_row["created_at"] + timedelta(seconds=1)
    legacy_row.update(
        state="send_started",
        send_started_at=started,
        attempt_count=2,
        provider_route="fake-sms",
    )
    delivery, attempt = migration._history_values(legacy_row)
    assert delivery["state"] == "unknown"
    assert attempt["number"] == 2 and attempt["started_at"] == started
    assert attempt["completed_at"] is None and attempt["outcome"] == ""
    assert attempt["idempotency_key"] is None and not attempt["retryable"]


def test_unknown_labels_are_replaced_by_safe_values(legacy_row):
    sensitive = "synthetic sensitive metadata"
    legacy_row.update(
        state="failed", provider_route=sensitive, template=sensitive, outcome_code=sensitive
    )
    delivery, attempt = migration._history_values(legacy_row)
    assert delivery["template"] == "legacy_unknown"
    assert delivery["provider_route"] == "" and delivery["outcome_code"] == "legacy_failed"
    assert sensitive not in repr((delivery, attempt))
    assert set(migration.SOURCE_FIELDS).isdisjoint(
        {"payload_ciphertext", "payload_nonce", "payload_key_id", "user_id"}
    )


def test_untrustworthy_start_is_not_invented_or_imported(legacy_row):
    legacy_row.update(
        state="send_started",
        attempt_count=1,
        send_started_at=legacy_row["created_at"] - timedelta(seconds=1),
    )
    delivery, attempt = migration._history_values(legacy_row)
    assert delivery["state"] == "unknown" and delivery["historical_attempt_count"] == 1
    assert attempt is None
