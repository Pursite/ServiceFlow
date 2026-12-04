from django.db.models import Q

from apps.tenants.payout import status_for_owner

from .models import (
    AccountKind,
    CompensationObligation,
    NoticePurpose,
    Wallet,
    WalletNoticeIntent,
    WalletOperation,
)
from .policy import now_db
from .services import owner_read


def owner_wallet(request, tenant_id):
    owner_read(request, tenant_id)
    return Wallet.objects.select_related("tenant").get(tenant_id=tenant_id)


def personal_wallet(request):
    return Wallet.objects.get(user_id=request.user.pk)


def balances(wallet, *, owner_id=None, evaluated_at=None, include_payout=True):
    amounts = dict(wallet.accounts.values_list("kind", "balance"))
    now = evaluated_at or now_db()
    if wallet.user_id:
        cash = amounts[AccountKind.PERSONAL]
        return {
            "funded_tomans": cash,
            "available_tomans": cash,
            "receivable_tomans": amounts[AccountKind.RECEIVABLE],
            "evaluated_at": now,
            "price_unit": "TOMAN",
        }
    cash = amounts[AccountKind.TENANT_FUNDS]
    reserved = amounts[AccountKind.TENANT_RESERVED]
    liabilities = amounts[AccountKind.PAYABLE]
    committed = min(cash, liabilities)
    next_due = (
        CompensationObligation.objects.filter(tenant_id=wallet.tenant_id, settled_at__isnull=True)
        .order_by("due_at", "id")
        .values_list("due_at", flat=True)
        .first()
    )
    restricted = next_due is not None and next_due <= now
    result = {
        "price_unit": "TOMAN",
        "funded_tomans": cash + reserved,
        "unreserved_tomans": cash,
        "reserved_tomans": reserved,
        "available_tomans": cash - committed,
        "committed_tomans": committed,
        "outstanding_tomans": liabilities,
        "unfunded_tomans": liabilities - committed,
        "net_tomans": cash + reserved - liabilities,
        "financially_restricted": restricted,
        "next_due_at": next_due,
        "evaluated_at": now,
    }
    if include_payout:
        payout_status = status_for_owner(wallet.tenant, owner_id)
        result.update(
            payout_status=payout_status,
            withdrawal_ceiling_tomans=cash - committed
            if payout_status == "VERIFIED" and not restricted
            else 0,
        )
    return result


def transactions(wallet):
    return (
        WalletOperation.objects.filter(Q(wallet=wallet) | Q(counterparty=wallet))
        .exclude(kind__in=("RESCHEDULE", "CUSTOMER_CANCEL"))
        .order_by("-recorded_at", "-id")
    )


def obligations(wallet):
    scope = {"customer_id": wallet.user_id} if wallet.user_id else {"tenant_id": wallet.tenant_id}
    return CompensationObligation.objects.filter(**scope).order_by("due_at", "id")


def notices(wallet, receiver):
    customer = (NoticePurpose.REFUND, NoticePurpose.CUSTOMER_ASSESSMENT, NoticePurpose.CREDITED)
    filter_by_wallet = (
        Q(operation__counterparty=wallet, purpose__in=customer)
        if wallet.user_id
        else Q(operation__wallet=wallet) & ~Q(purpose__in=customer)
    )
    now = now_db()
    return (
        WalletNoticeIntent.objects.filter(filter_by_wallet, recipient_id=receiver, due_at__lte=now)
        .filter(
            ~Q(purpose=NoticePurpose.REMINDER)
            | Q(obligation__settled_at__isnull=True, expires_at__gt=now)
        )
        .order_by("-due_at", "-id")
    )
