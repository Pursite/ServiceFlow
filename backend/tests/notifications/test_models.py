from datetime import timedelta
from uuid import uuid4

import pytest
from apps.notifications.models import DeliveryAttempt, NotificationDelivery, State
from django.db import IntegrityError, transaction
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


def assert_constraint(name, write):
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        write()
    assert error.value.__cause__.diag.constraint_name == name


@pytest.fixture
def delivery():
    return NotificationDelivery.objects.create(
        id=uuid4(),
        channel="email",
        template="security_notice",
        locale="en",
        provider_route="test-email",
        expires_at=timezone.now() + timedelta(minutes=5),
        ciphertext=b"encrypted synthetic message",
        nonce=b"N" * 12,
        key_id="test",
        envelope_version=1,
    )


def test_legacy_unknown_locale_only_for_terminal_rows(delivery):
    queryset = NotificationDelivery.objects.filter(pk=delivery.pk)
    assert_constraint("notif_locale_origin_ck", lambda: queryset.update(locale="und"))
    historical = NotificationDelivery.objects.create(
        channel="email",
        template="confirm_email",
        locale="und",
        is_legacy=True,
        historical_attempt_count=0,
        state=State.CANCELLED,
        outcome_code="legacy_cancelled",
        expires_at=timezone.now() + timedelta(minutes=1),
    )
    assert historical.locale == "und" and historical.finished_at is None
    assert_constraint(
        "notif_locale_origin_ck",
        lambda: queryset.update(locale="und", is_legacy=True, historical_attempt_count=0),
    )


def test_terminal_scrubbing_and_claim_consistency(delivery):
    queryset = NotificationDelivery.objects.filter(pk=delivery.pk)
    now = timezone.now()
    assert_constraint(
        "notif_payload_lifecycle_ck",
        lambda: queryset.update(
            state=State.FAILED, finished_at=now, outcome_code="invalid_payload"
        ),
    )
    assert_constraint("notif_leases_ck", lambda: queryset.update(state=State.CLAIMED))
    assert (
        queryset.update(
            state=State.FAILED,
            finished_at=now,
            outcome_code="invalid_payload",
            ciphertext=None,
            nonce=None,
            key_id=None,
            envelope_version=None,
        )
        == 1
    )


def test_attempt_number_and_completion_constraints(delivery):
    now = timezone.now()
    DeliveryAttempt.objects.create(
        delivery=delivery, number=1, provider_route="test-email", started_at=now
    )
    assert_constraint(
        "notif_attempt_number_uniq",
        lambda: DeliveryAttempt.objects.create(
            delivery=delivery,
            number=1,
            provider_route="test-email",
            started_at=now,
        ),
    )
    assert_constraint(
        "notif_attempt_outcome_ck",
        lambda: delivery.attempts.update(completed_at=now, outcome=""),
    )
