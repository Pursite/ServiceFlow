"""Read-only delivery status and operational projections for business applications."""

from dataclasses import dataclass
from uuid import UUID

from django.db.models import Count, Exists

from .contracts import BOOKING_TEMPLATE
from .models import Channel, NotificationDelivery
from .models import State as DeliveryState


@dataclass(frozen=True)
class DeliveryStatus:
    state: DeliveryState
    outcome_code: str
    attempt_count: int


def delivery_status(identifier: UUID) -> DeliveryStatus | None:
    row = (
        NotificationDelivery.objects.filter(pk=identifier)
        .values_list("state", "outcome_code", "attempt_count")
        .first()
    )
    if row is None:
        return None
    state, code, count = row
    return DeliveryStatus(DeliveryState(state), code, count)


def booking_sms_replacement_candidate(identifier):
    return Exists(
        NotificationDelivery.objects.filter(
            pk=identifier,
            channel=Channel.SMS,
            template=BOOKING_TEMPLATE,
            state=DeliveryState.QUEUED,
            attempt_count=0,
            outcome_code="provider_unavailable",
        )
    )


def booking_delivery_failure_counts():
    return dict(
        NotificationDelivery.objects.filter(
            template=BOOKING_TEMPLATE, state__in=(DeliveryState.UNKNOWN, DeliveryState.FAILED)
        )
        .order_by()
        .values_list("state")
        .annotate(count=Count("pk"))
    )
