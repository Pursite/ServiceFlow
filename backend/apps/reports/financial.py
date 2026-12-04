"""Financial reports use typed operations and persisted evidence as separate query roots."""

from django.db.models import Count, Q, Sum

from apps.bookings.models import AdmissionMode
from apps.payments.models import (
    PaymentApplication,
    PaymentAttempt,
    PaymentEvent,
    PaymentIntent,
    PaymentReceipt,
    Purpose,
    State,
)
from apps.wallets.models import (
    CompensationObligation,
    DepositReservation,
    WalletOperation,
)
from apps.wallets.selectors import balances, obligations, transactions

from .selectors import within


def customer_intents(actor, tenant_id=None):
    rows = PaymentIntent.objects.filter(
        payer_id=actor,
        purpose__in=(Purpose.PERSONAL_TOP_UP, Purpose.BOOKING_DEPOSIT),
    )
    if tenant_id is not None:
        rows = rows.filter(Q(tenant_id=tenant_id) | Q(tenant__isnull=True))
    return rows


def trusted_applications():
    return PaymentApplication.objects.filter(
        receipt__attempt__synthetic=False,
        operation__journalentry__sealed_at__isnull=False,
    ).filter(
        Q(intent__booking__isnull=True) | Q(intent__booking__admission_mode=AdmissionMode.CHECKOUT)
    )


def payment_summary(intents, period):
    intents = intents.filter(
        Q(booking__isnull=True) | Q(booking__admission_mode=AdmissionMode.CHECKOUT)
    )
    attempts = PaymentAttempt.objects.filter(intent__in=intents, synthetic=False)
    verified = within(PaymentReceipt.objects.filter(attempt__in=attempts), "verified_at", period)
    applied = within(trusted_applications().filter(intent__in=intents), "recorded_at", period)
    failed = within(PaymentEvent.objects.filter(attempt__in=attempts), "recorded_at", period)
    pending = within(attempts, "created_at", period)
    return {
        "verified": _rollup(verified, ("attempt__method",), "principal_tomans"),
        "applied": _rollup(
            applied, ("disposition", "receipt__attempt__method"), "receipt__principal_tomans"
        ),
        **failed.aggregate(
            failed=Count("attempt", distinct=True, filter=Q(state=State.FAILED)),
            cancelled=Count("attempt", distinct=True, filter=Q(state=State.CANCELLED)),
        ),
        **pending.aggregate(
            pending=Count(
                "pk",
                filter=Q(
                    state__in=(
                        State.CREATED,
                        State.INITIATING,
                        State.AWAITING_CUSTOMER,
                        State.AWAITING_VERIFICATION,
                    )
                ),
            ),
            unknown=Count("pk", filter=Q(state=State.UNKNOWN)),
            verified_unapplied=Count(
                "pk", filter=Q(state=State.VERIFIED, receipt__paymentapplication__isnull=True)
            ),
        ),
    }


def _rollup(rows, keys, amount):
    results = (
        rows.order_by().values(*keys).annotate(count=Count("pk"), amount=Sum(amount, default=0))
    )
    return [
        {
            "group": [row[key] for key in keys],
            "count": row["count"],
            "amount_tomans": str(row["amount"]),
        }
        for row in results
    ]


def real_movements(wallet, tenant_id=None):
    operations = transactions(wallet)
    applications = trusted_applications()
    reservations = DepositReservation.objects.filter(
        origin_id__in=applications.filter(disposition="BOOKING").values("operation_id"),
    )
    compensation = CompensationObligation.objects.filter(reservation__in=reservations)
    if tenant_id:
        reservations = reservations.filter(booking__tenant_id=tenant_id)
        compensation = compensation.filter(tenant_id=tenant_id)
        applications = applications.filter(
            Q(intent__tenant_id=tenant_id) | Q(intent__tenant__isnull=True)
        )
    operations = operations.filter(journalentry__sealed_at__isnull=False).filter(
        Q(pk__in=applications.values("operation_id"))
        | Q(pk__in=reservations.values("terminal_id"))
        | Q(pk__in=compensation.values("settlement_id"))
    )
    return operations, compensation


def wallet_summary(wallet, period, now, *, owner_id=None, tenant_id=None):
    if wallet is None:
        return None
    snapshot = balances(wallet, owner_id=owner_id, evaluated_at=now, include_payout=False)
    snapshot = {
        key: str(value) if key.endswith("_tomans") else value for key, value in snapshot.items()
    }
    operations, eligible_obligations = real_movements(wallet, tenant_id)
    assessed = within(
        obligations(wallet).filter(pk__in=eligible_obligations.values("pk")), "assessed_at", period
    )
    return {
        "current": snapshot,
        "movements": _rollup(within(operations, "recorded_at", period), ("kind",), "amount_tomans"),
        "compensation_assessed_tomans": str(
            assessed.aggregate(total=Sum("amount_tomans", default=0))["total"]
        ),
    }


def payment_history(intents, period, *, investigation=False):
    attempts = PaymentAttempt.objects.filter(intent__in=intents)
    if not investigation:
        attempts = attempts.filter(synthetic=False).filter(
            Q(intent__booking__isnull=True)
            | Q(intent__booking__admission_mode=AdmissionMode.CHECKOUT)
        )
    return (
        within(attempts, "created_at", period)
        .values(
            "id",
            "intent_id",
            "intent__purpose",
            "intent__tenant_id",
            "intent__booking_id",
            "intent__amount_tomans",
            "state",
            "method",
            "synthetic",
            "created_at",
            "receipt__id",
            "receipt__principal_tomans",
            "receipt__verified_at",
            "receipt__paymentapplication__recorded_at",
            "receipt__paymentapplication__disposition",
        )
        .order_by("-created_at", "-id")
    )


def wallet_history(wallet, period, kind, *, tenant_id=None, investigation=False):
    if wallet is None:
        return WalletOperation.objects.none(), "recorded_at"
    actual_operations, eligible_obligations = real_movements(wallet, tenant_id)
    if kind == "compensation":
        rows = obligations(wallet)
        if not investigation:
            rows = rows.filter(pk__in=eligible_obligations.values("pk"))
        return within(rows, "assessed_at", period).values(
            "id",
            "amount_tomans",
            "assessed_at",
            "due_at",
            "settled_at",
        ).order_by("-assessed_at", "-id"), "assessed_at"
    rows = transactions(wallet) if investigation else actual_operations
    return within(rows, "recorded_at", period).values(
        "id",
        "kind",
        "amount_tomans",
        "compensation_tomans",
        "recorded_at",
    ).order_by("-recorded_at", "-id"), "recorded_at"
