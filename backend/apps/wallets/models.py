from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from .policy import MAX_BALANCE

USER = settings.AUTH_USER_MODEL


class Wallet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.OneToOneField(USER, null=True, on_delete=models.DO_NOTHING, db_constraint=False)
    tenant = models.OneToOneField(
        "tenants.Tenant", null=True, on_delete=models.DO_NOTHING, db_constraint=False
    )

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(user__isnull=False, tenant__isnull=True)
                | Q(user__isnull=True, tenant__isnull=False),
                name="wallet_owner_xor_ck",
            )
        ]


class AccountKind(models.TextChoices):
    PERSONAL = "PERSONAL"
    TENANT_FUNDS = "TENANT_FUNDS"
    TENANT_RESERVED = "TENANT_RESERVED"
    RECEIVABLE = "RECEIVABLE"
    PAYABLE = "PAYABLE"
    CLEARING = "CLEARING"


class LedgerAccount(models.Model):
    wallet = models.ForeignKey(
        Wallet, on_delete=models.DO_NOTHING, null=True, related_name="accounts", db_constraint=False
    )
    kind = models.CharField(max_length=16, choices=AccountKind)
    balance = models.BigIntegerField(default=0)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["wallet", "kind"], name="wallet_account_kind_uq"),
            models.UniqueConstraint(
                fields=["kind"], condition=Q(wallet__isnull=True), name="wallet_platform_kind_uq"
            ),
            models.CheckConstraint(
                condition=(
                    Q(wallet__isnull=True, kind=AccountKind.CLEARING)
                    | (
                        Q(wallet__isnull=False, kind__in=AccountKind.values)
                        & ~Q(kind=AccountKind.CLEARING)
                    )
                )
                & Q(balance__range=(0, MAX_BALANCE)),
                name="wallet_account_shape_ck",
            ),
        ]


class FundingPurpose(models.TextChoices):
    TOP_UP = "TOP_UP"
    BOOKING = "BOOKING"
    BOOKING_RETURN = "BOOKING_RETURN"


class FundingMethod(models.TextChoices):
    GATEWAY = "GATEWAY"
    WALLET = "WALLET"


class FundingEvidence(models.Model):
    reference = models.UUIDField(primary_key=True, editable=False)
    purpose = models.CharField(max_length=14, choices=FundingPurpose)
    method = models.CharField(max_length=7, choices=FundingMethod)
    wallet = models.ForeignKey(Wallet, null=True, on_delete=models.PROTECT)
    booking = models.ForeignKey("bookings.Booking", null=True, on_delete=models.PROTECT)
    amount_tomans = models.BigIntegerField()
    total_tomans = models.BigIntegerField(null=True)
    deposit_policy = models.CharField(max_length=20, blank=True)
    price_unit = models.CharField(max_length=5, default="TOMAN")
    verified_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(price_unit="TOMAN")
                & (
                    Q(
                        purpose=FundingPurpose.TOP_UP,
                        method=FundingMethod.GATEWAY,
                        wallet__isnull=False,
                        booking__isnull=True,
                        amount_tomans__range=(100_000, 10_000_000),
                        total_tomans__isnull=True,
                        deposit_policy="",
                    )
                    | Q(
                        purpose=FundingPurpose.BOOKING_RETURN,
                        method=FundingMethod.GATEWAY,
                        wallet__isnull=False,
                        booking__isnull=False,
                        total_tomans__isnull=False,
                        total_tomans__range=(10, 4_999_999_995),
                        deposit_policy="TEN_PERCENT_V1",
                        amount_tomans__range=(10, 500_000_000),
                    )
                    | (
                        Q(
                            purpose=FundingPurpose.BOOKING,
                            method__in=FundingMethod.values,
                            wallet__isnull=True,
                            booking__isnull=False,
                            total_tomans__isnull=False,
                            total_tomans__range=(10, 4_999_999_995),
                            amount_tomans__gt=0,
                            amount_tomans__lte=F("total_tomans"),
                        )
                        & ~Q(deposit_policy="")
                    )
                ),
                name="wallet_evidence_shape_ck",
            )
        ]


class OperationKind(models.TextChoices):
    TOP_UP = "TOP_UP"
    BOOKING_RETURN = "BOOKING_RETURN"
    RESERVE = "RESERVE"
    RESCHEDULE = "RESCHEDULE"
    CUSTOMER_CANCEL = "CUSTOMER_CANCEL"
    MUTUAL_REFUND = "MUTUAL_REFUND"
    PROVIDER_REFUND = "PROVIDER_REFUND"
    RELEASE = "RELEASE"
    SETTLE = "SETTLE"


class WalletOperation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    kind = models.CharField(max_length=18, choices=OperationKind)
    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT)
    counterparty = models.ForeignKey(Wallet, null=True, on_delete=models.PROTECT, related_name="+")
    evidence = models.OneToOneField(FundingEvidence, null=True, on_delete=models.PROTECT)
    booking_event = models.OneToOneField(
        "bookings.BookingEvent", null=True, on_delete=models.PROTECT
    )
    actor = models.ForeignKey(USER, null=True, on_delete=models.PROTECT)
    source = models.UUIDField()
    request_key = models.UUIDField(null=True)
    input_revision = models.PositiveBigIntegerField(null=True)
    amount_tomans = models.BigIntegerField(default=0)
    compensation_tomans = models.BigIntegerField(default=0)
    historical_difference = models.BooleanField(default=False)
    correlation_id = models.UUIDField()
    recorded_at = models.DateTimeField()
    policy_version = models.PositiveSmallIntegerField(default=1)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["kind", "source"], name="wallet_operation_source_uq"),
            models.UniqueConstraint(
                fields=["actor", "request_key"], name="wallet_operation_replay_uq"
            ),
            models.CheckConstraint(
                condition=Q(
                    kind__in=OperationKind.values,
                    amount_tomans__range=(0, MAX_BALANCE),
                    compensation_tomans__range=(0, MAX_BALANCE),
                    policy_version=1,
                )
                & (
                    Q(
                        kind=OperationKind.SETTLE,
                        request_key__isnull=False,
                        actor__isnull=False,
                        input_revision__gt=0,
                        input_revision__isnull=False,
                    )
                    | (
                        ~Q(kind=OperationKind.SETTLE)
                        & Q(request_key__isnull=True, input_revision__isnull=True)
                    )
                ),
                name="wallet_operation_shape_ck",
            ),
        ]
        indexes = [
            models.Index(fields=["wallet", "-recorded_at", "-id"]),
            models.Index(fields=["counterparty", "-recorded_at", "-id"]),
        ]


class JournalEntry(models.Model):
    operation = models.OneToOneField(WalletOperation, primary_key=True, on_delete=models.PROTECT)
    sealed_at = models.DateTimeField(null=True)

    class Meta:
        default_permissions = ()


class PostingSide(models.TextChoices):
    DEBIT = "D"
    CREDIT = "C"


class LedgerPosting(models.Model):
    journal = models.ForeignKey(JournalEntry, on_delete=models.PROTECT)
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT)
    side = models.CharField(max_length=1, choices=PostingSide)
    amount_tomans = models.BigIntegerField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(side__in=PostingSide.values, amount_tomans__range=(1, MAX_BALANCE)),
                name="wallet_posting_shape_ck",
            ),
            models.UniqueConstraint(fields=["journal", "account"], name="wallet_posting_once_uq"),
        ]


class ReservationState(models.TextChoices):
    RESERVED = "RESERVED"
    REFUNDED = "REFUNDED"
    RELEASED = "RELEASED"


class DepositReservation(models.Model):
    booking = models.OneToOneField("bookings.Booking", primary_key=True, on_delete=models.PROTECT)
    origin = models.OneToOneField(WalletOperation, on_delete=models.PROTECT, related_name="+")
    last_event = models.ForeignKey(
        "bookings.BookingEvent", on_delete=models.PROTECT, related_name="+"
    )
    terminal = models.OneToOneField(
        WalletOperation, null=True, on_delete=models.PROTECT, related_name="+"
    )
    appointment_ends_at = models.DateTimeField()
    release_at = models.DateTimeField()
    state = models.CharField(
        max_length=8, choices=ReservationState, default=ReservationState.RESERVED
    )

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(release_at__gt=F("appointment_ends_at"))
                & (
                    Q(state=ReservationState.RESERVED, terminal__isnull=True)
                    | Q(
                        state__in=(ReservationState.REFUNDED, ReservationState.RELEASED),
                        terminal__isnull=False,
                    )
                ),
                name="wallet_reservation_shape_ck",
            )
        ]
        indexes = [
            models.Index(
                fields=["release_at", "booking"],
                condition=Q(state=ReservationState.RESERVED),
                name="wallet_reservation_due_idx",
            )
        ]


class CompensationObligation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    reservation = models.OneToOneField(DepositReservation, on_delete=models.PROTECT)
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT)
    customer = models.ForeignKey(USER, on_delete=models.PROTECT)
    assessment = models.OneToOneField(WalletOperation, on_delete=models.PROTECT, related_name="+")
    settlement = models.OneToOneField(
        WalletOperation, null=True, on_delete=models.PROTECT, related_name="+"
    )
    amount_tomans = models.BigIntegerField()
    assessed_at = models.DateTimeField()
    due_at = models.DateTimeField()
    settled_at = models.DateTimeField(null=True)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_tomans__range=(1, MAX_BALANCE), due_at__gt=F("assessed_at"))
                & (
                    Q(settled_at__isnull=True, settlement__isnull=True, revision=1)
                    | Q(
                        settled_at__isnull=False,
                        settled_at__gte=F("assessed_at"),
                        settlement__isnull=False,
                        revision=2,
                    )
                ),
                name="wallet_compensation_shape_ck",
            )
        ]
        indexes = [
            models.Index(
                fields=["tenant", "due_at", "id"],
                condition=Q(settled_at__isnull=True),
                name="wallet_overdue_tenant_idx",
            ),
            models.Index(
                fields=["due_at", "id"],
                condition=Q(settled_at__isnull=True),
                name="wallet_compensation_due_idx",
            ),
            models.Index(fields=["customer", "due_at", "id"], name="wallet_receivable_history_idx"),
        ]


class NoticePurpose(models.TextChoices):
    REFUND = "REFUND"
    CUSTOMER_ASSESSMENT = "CUSTOMER_ASSESSMENT"
    OWNER_ASSESSMENT = "OWNER_ASSESSMENT"
    OWNER_NEGATIVE = "OWNER_NEGATIVE"
    REMINDER = "REMINDER"
    OVERDUE = "OVERDUE"
    CREDITED = "CREDITED"
    REOPENED = "REOPENED"


class NoticeState(models.TextChoices):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    SKIPPED = "SKIPPED"


class WalletNoticeIntent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    operation = models.ForeignKey(WalletOperation, on_delete=models.PROTECT)
    obligation = models.ForeignKey(CompensationObligation, null=True, on_delete=models.PROTECT)
    recipient = models.ForeignKey(USER, on_delete=models.PROTECT)
    purpose = models.CharField(max_length=20, choices=NoticePurpose)
    locale = models.CharField(max_length=2)
    due_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    next_attempt_at = models.DateTimeField()
    state = models.CharField(max_length=7, choices=NoticeState, default=NoticeState.PENDING)
    delivery_id = models.UUIDField(null=True, unique=True)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["operation", "purpose", "recipient"], name="wallet_notice_source_uq"
            ),
            models.CheckConstraint(
                condition=Q(
                    purpose__in=NoticePurpose.values,
                    locale__in=("fa", "en"),
                    expires_at__gt=F("due_at"),
                )
                & (
                    Q(state=NoticeState.QUEUED, delivery_id__isnull=False)
                    | Q(
                        state__in=(NoticeState.PENDING, NoticeState.SKIPPED),
                        delivery_id__isnull=True,
                    )
                ),
                name="wallet_notice_shape_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "id"],
                condition=Q(state=NoticeState.PENDING),
                name="wallet_notice_due_idx",
            ),
            models.Index(fields=["recipient", "-due_at", "-id"]),
        ]
