from uuid import UUID

from django.db import DatabaseError, connection, transaction

from apps.accounts.services.authentication import lock_public_session
from apps.tenants.models import Membership, MemberStatus, Role, Tenant
from apps.tenants.services import fail

from .models import CompensationObligation, WalletOperation

ERRORS = {
    "not_found": 404,
    "stale_revision": 412,
    "idempotency_conflict": 409,
    "wallet_funding_unavailable": 503,
    "wallet_funds_unavailable": 409,
    "wallet_invalid_source": 409,
    "wallet_invalid_state": 409,
    "wallet_not_due": 409,
}


def _apply(query, *args):
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '3s'")
            cursor.execute("SET LOCAL statement_timeout = '5s'")
            cursor.execute(query, args)
            identifier = cursor.fetchone()[0]
    except DatabaseError as error:
        diag = getattr(error.__cause__, "diag", None)
        code = getattr(diag, "message_primary", "")
        if code in ERRORS:
            fail(code, ERRORS[code])
        if getattr(diag, "constraint_name", "") == "wallet_operation_replay_uq":
            fail("idempotency_conflict")
        if getattr(error.__cause__, "sqlstate", "") in {"40P01", "40001", "55P03", "57014"}:
            fail("wallet_temporarily_unavailable", 503, retry_after=1)
        raise
    return WalletOperation.objects.get(pk=identifier)


def record_verified_top_up(reference: UUID):
    """Consume already-persisted evidence. No runtime evidence issuer is installed."""
    return _apply("SELECT public.wallets_top_up(%s)", reference)


def apply_booking_event(identifier: UUID):
    """Apply a trusted, supported Booking event under its tenant serialization lock."""
    return _apply("SELECT public.wallets_booking_event(%s)", identifier)


def holds_dispute_release(_booking_id):
    """Future Tickets integration must report a hold when it cannot verify eligibility."""
    return False


def release_deposit(booking_id: UUID):
    if holds_dispute_release(booking_id):
        fail("wallet_not_due")
    return _apply("SELECT public.wallets_release(%s)", booking_id)


def owner_memberships(user_id):
    return Membership.objects.filter(user_id=user_id, role=Role.OWNER, status=MemberStatus.ACTIVE)


def owner_read(request, tenant_id):
    if not owner_memberships(request.user.pk).filter(tenant_id=tenant_id).exists():
        fail("not_found", 404)


@transaction.atomic
def settle(request, tenant_id, obligation_id, revision, request_key):
    actor = lock_public_session(request)
    tenant = Tenant.objects.select_for_update().filter(pk=tenant_id).first()
    if tenant is None:
        fail("not_found", 404)
    owner_read(request, tenant_id)
    if not CompensationObligation.objects.filter(pk=obligation_id, tenant_id=tenant_id).exists():
        fail("not_found", 404)
    return _apply(
        "SELECT public.wallets_settle(%s, %s, %s, %s, %s)",
        obligation_id,
        actor.pk,
        request_key,
        revision,
        request.correlation_id,
    )


def return_booking_payment(reference: UUID):
    """Credit a verified Booking payment with a definitive reconciliation disposition."""
    return _apply("SELECT public.wallets_return_booking_payment(%s)", reference)
