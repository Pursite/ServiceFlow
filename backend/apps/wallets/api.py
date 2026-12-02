from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers as s
from rest_framework.response import Response

from apps.scheduling.rate_limits import require_budget_for
from apps.scheduling.serializers import StrictSerializer
from apps.tenants import api as tenants
from apps.tenants import payout
from apps.tenants.services import fail

from . import selectors, services
from .models import NoticePurpose, OperationKind
from .policy import now_db


def revision(request):
    value = tenants.revision(request)
    if value is None:
        fail("revision_required", 428)
    if value > 9_223_372_036_854_775_807:
        fail("stale_revision", 412)
    return value


class PersonalBalance(s.Serializer):
    price_unit = s.ChoiceField(choices=["TOMAN"])
    funded_tomans = s.CharField()
    available_tomans = s.CharField()
    receivable_tomans = s.CharField()
    evaluated_at = s.DateTimeField()


class TenantBalance(s.Serializer):
    price_unit = s.ChoiceField(choices=["TOMAN"])
    funded_tomans = s.CharField()
    unreserved_tomans = s.CharField()
    reserved_tomans = s.CharField()
    available_tomans = s.CharField()
    committed_tomans = s.CharField()
    outstanding_tomans = s.CharField()
    unfunded_tomans = s.CharField()
    net_tomans = s.CharField()
    withdrawal_ceiling_tomans = s.CharField()
    financially_restricted = s.BooleanField()
    next_due_at = s.DateTimeField(allow_null=True)
    evaluated_at = s.DateTimeField()
    payout_status = s.CharField()


class HistoryItem(s.Serializer):
    id = s.UUIDField()
    kind = s.ChoiceField(choices=OperationKind.values)
    amount_tomans = s.CharField()
    compensation_tomans = s.CharField()
    recorded_at = s.DateTimeField()
    price_unit = s.ChoiceField(choices=["TOMAN"], default="TOMAN")


class ObligationItem(s.Serializer):
    id = s.UUIDField()
    amount_tomans = s.CharField()
    assessed_at = s.DateTimeField()
    due_at = s.DateTimeField()
    settled_at = s.DateTimeField(allow_null=True)
    status = s.SerializerMethodField()
    revision = s.CharField()

    def get_status(self, row) -> str:
        if row.settled_at is not None:
            return "SETTLED"
        return "OVERDUE" if row.due_at <= self.context["now"] else "UNPAID"


class NoticeItem(s.Serializer):
    id = s.UUIDField()
    purpose = s.ChoiceField(choices=NoticePurpose.values)
    due_at = s.DateTimeField()


class SettlementResult(s.Serializer):
    id = s.UUIDField()
    amount_tomans = s.CharField()
    settled_at = s.DateTimeField(source="recorded_at")
    revision = s.CharField(default="2")


class WalletView(tenants.PrivateView):
    def wallet(self, request, tenant_id):
        return (
            selectors.owner_wallet(request, tenant_id)
            if tenant_id
            else selectors.personal_wallet(request)
        )


class PersonalSummary(WalletView):
    @tenants.schema(PersonalBalance)
    def get(self, request):
        return Response(PersonalBalance(selectors.balances(self.wallet(request, None))).data)


class TenantSummary(WalletView):
    @tenants.schema(TenantBalance)
    def get(self, request, tenant_id):
        return Response(
            TenantBalance(
                selectors.balances(self.wallet(request, tenant_id), owner_id=request.user.pk)
            ).data
        )


class WalletPage(tenants.TenantPagination):
    page_size_query_param = "page_size"
    max_page_size = 100
    ordering = ("-recorded_at", "-id")


class WalletList(WalletView):
    pagination_class = WalletPage
    query_fields = ("cursor", "page_size")


class History(WalletList):
    serializer_class = HistoryItem

    @tenants.schema(HistoryItem(many=True), query=(tenants.CURSOR,))
    def get(self, request, tenant_id=None):
        rows = selectors.transactions(self.wallet(request, tenant_id))
        return self.get_paginated_response(
            HistoryItem(self.paginate_queryset(rows), many=True).data
        )


class ObligationPage(WalletPage):
    ordering = ("due_at", "id")


class Obligations(WalletList):
    serializer_class = ObligationItem
    pagination_class = ObligationPage

    @tenants.schema(ObligationItem(many=True), query=(tenants.CURSOR,))
    def get(self, request, tenant_id=None):
        rows = selectors.obligations(self.wallet(request, tenant_id))
        result = ObligationItem(self.paginate_queryset(rows), many=True, context={"now": now_db()})
        return self.get_paginated_response(result.data)


class NoticePage(WalletPage):
    ordering = ("-due_at", "-id")


class Notices(WalletList):
    serializer_class = NoticeItem
    pagination_class = NoticePage

    @tenants.schema(NoticeItem(many=True), query=(tenants.CURSOR,))
    def get(self, request, tenant_id=None):
        rows = selectors.notices(self.wallet(request, tenant_id), request.user.pk)
        return self.get_paginated_response(NoticeItem(self.paginate_queryset(rows), many=True).data)


class Settle(WalletView):
    @tenants.schema(SettlementResult, StrictSerializer, version=True, key=True)
    def post(self, request, tenant_id, obligation_id):
        require_budget_for(request, namespace="wallets", operation="settle", limits=(12, 60, 1200))
        body = StrictSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        result = services.settle(
            request, tenant_id, obligation_id, revision(request), tenants.idempotency_key(request)
        )
        return tenants.with_revision(SettlementResult(result).data, 2)


class PayoutInput(StrictSerializer):
    sheba = s.CharField(max_length=64, write_only=True)


class PayoutOutput(s.Serializer):
    status = s.CharField()
    revision = s.CharField()
    masked_sheba = s.CharField(allow_null=True)
    submitted_at = s.DateTimeField(allow_null=True)
    reviewed_at = s.DateTimeField(allow_null=True)
    decision_reason = s.CharField(allow_blank=True)
    submission_enabled = s.BooleanField()


class PayoutAccount(WalletView):
    @tenants.schema(PayoutOutput)
    def get(self, request, tenant_id):
        result = payout.read(request, tenant_id)
        return tenants.with_revision(PayoutOutput(result).data, result["revision"])

    @tenants.schema(PayoutOutput, PayoutInput, version=True)
    @method_decorator(sensitive_variables())
    def put(self, request, tenant_id):
        require_budget_for(request, namespace="wallets", operation="payout", limits=(8, 30, 600))
        data = PayoutInput(data=request.data)
        data.is_valid(raise_exception=True)
        result = payout.submit(request, tenant_id, revision(request), data.validated_data["sheba"])
        return tenants.with_revision(PayoutOutput(result).data, result["revision"])
