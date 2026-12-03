"""Financial eligibility for new reservations. Lifecycle servicing is independent."""

from django.db import DatabaseError, transaction

from apps.tenants.services import fail

from .models import CompensationObligation
from .policy import now_db


def overdue(tenant_id, now):
    return CompensationObligation.objects.filter(
        tenant_id=tenant_id, settled_at__isnull=True, due_at__lte=now
    )


def is_restricted(tenant_id, *, now=None):
    """Call under the tenant lock for hold admission and payment confirmation."""
    try:
        with transaction.atomic():
            return overdue(tenant_id, now if now is not None else now_db()).exists()
    except DatabaseError:
        fail("booking_check_unavailable", 503, retry_after=1)


def require_new_booking(tenant_id, *, now=None):
    if is_restricted(tenant_id, now=now):
        fail("booking_admission_unavailable", 409)
