from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.accounts.models import AuthenticationDelivery
from apps.notifications.models import NotificationDelivery
from django.db import connection, transaction
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


def import_history():
    migration = import_module("apps.notifications.migrations.0002_import_legacy_delivery_history")
    history = MigrationLoader(connection).project_state(
        [
            ("notifications", "0001_initial"),
            ("accounts", "0002_phoneownershiprevision_securityadmission_and_more"),
        ]
    )
    migration.import_legacy_delivery_history(history.apps, SimpleNamespace(connection=connection))


def test_empty_legacy_import_creates_no_rows():
    assert not AuthenticationDelivery.objects.exists()
    import_history()
    assert not NotificationDelivery.objects.exists()


def test_populated_import_preserves_ids_and_unknown_locale_without_payload():
    expires = timezone.now() + timedelta(minutes=5)
    pending = AuthenticationDelivery.objects.create(
        kind="security_notice",
        channel="email",
        template="security_notice",
        expires_at=expires,
        payload_ciphertext=b"legacy encrypted data",
        payload_nonce=b"N" * 12,
        payload_key_id="old",
    )
    started_at = timezone.now()
    uncertain = AuthenticationDelivery.objects.create(
        kind="security_notice",
        channel="email",
        template="security_notice",
        expires_at=expires,
        created_at=started_at,
        payload_ciphertext=b"legacy encrypted data",
        payload_nonce=b"N" * 12,
        payload_key_id="old",
        state="send_started",
        attempt_count=1,
        send_started_at=started_at,
        worker_claim_token=uuid4(),
        worker_lease_until=expires,
        provider_route="test-email",
    )
    import_history()
    import_history()
    rows = {row.id: row for row in NotificationDelivery.objects.all()}
    assert set(rows) == {pending.id, uncertain.id}
    assert {row.locale for row in rows.values()} == {"und"}
    assert {row.state for row in rows.values()} == {"cancelled", "unknown"}
    assert all(
        row.is_legacy and row.ciphertext is None and row.guard_ref is None for row in rows.values()
    )
    assert not rows[pending.id].attempts.exists()
    assert rows[uncertain.id].attempts.get().started_at == started_at
    assert rows[uncertain.id].attempts.get().completed_at is None
    assert (
        AuthenticationDelivery.objects.filter(pk=pending.id)
        .values_list("payload_ciphertext", flat=True)
        .get()
        == b"legacy encrypted data"
    )


def test_existing_delivery_uuid_aborts_without_overwriting():
    expires = timezone.now() + timedelta(minutes=5)
    legacy = AuthenticationDelivery.objects.create(
        kind="security_notice",
        channel="email",
        template="security_notice",
        expires_at=expires,
        payload_ciphertext=b"legacy encrypted data",
        payload_nonce=b"N" * 12,
        payload_key_id="old",
    )
    current = NotificationDelivery.objects.create(
        id=legacy.id,
        channel="email",
        template="security_notice",
        locale="en",
        expires_at=expires,
        provider_route="test-email",
        envelope_version=1,
        key_id="current",
        nonce=b"X" * 12,
        ciphertext=b"current encrypted data",
    )

    with pytest.raises(RuntimeError, match="history collision"), transaction.atomic():
        import_history()

    current.refresh_from_db()
    assert not current.is_legacy and current.state == "queued"
    assert current.ciphertext == b"current encrypted data"
