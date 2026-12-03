from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Purpose(models.TextChoices):
    PERSONAL_TOP_UP = "PERSONAL_TOP_UP"
    TENANT_TOP_UP = "TENANT_TOP_UP"
    BOOKING_DEPOSIT = "BOOKING_DEPOSIT"


class Method(models.TextChoices):
    GATEWAY = "GATEWAY"
    WALLET = "WALLET"


class State(models.TextChoices):
    CREATED = "CREATED"
    INITIATING = "INITIATING"
    AWAITING_CUSTOMER = "AWAITING_CUSTOMER"
    AWAITING_VERIFICATION = "AWAITING_VERIFICATION"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    VERIFIED = "VERIFIED"


class Disposition(models.TextChoices):
    TOP_UP = "TOP_UP"
    BOOKING = "BOOKING"
    ALTERNATIVE_CREDIT = "ALTERNATIVE_CREDIT"


class PaymentIntent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    tenant = models.ForeignKey("tenants.Tenant", null=True, on_delete=models.PROTECT)
    wallet = models.ForeignKey("wallets.Wallet", null=True, on_delete=models.PROTECT)
    booking = models.OneToOneField("bookings.Booking", null=True, on_delete=models.PROTECT)
    purpose = models.CharField(max_length=16, choices=Purpose)
    amount_tomans = models.BigIntegerField()
    price_unit = models.CharField(max_length=5, default="TOMAN")
    accepted_total_tomans = models.BigIntegerField(null=True)
    deposit_policy = models.CharField(max_length=20, blank=True)
    terms_version = models.PositiveSmallIntegerField()
    locale = models.CharField(max_length=2)
    created_at = models.DateTimeField()
    correlation_id = models.UUIDField()

    class Meta:
        default_permissions = ()
        indexes = [
            models.Index(fields=["payer", "-created_at", "-id"]),
            models.Index(fields=["tenant", "-created_at", "-id"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(price_unit="TOMAN", terms_version=1, locale__in=("fa", "en"))
                & (
                    Q(
                        purpose=Purpose.BOOKING_DEPOSIT,
                        wallet__isnull=True,
                        booking__isnull=False,
                        tenant__isnull=False,
                        deposit_policy="TEN_PERCENT_V1",
                        accepted_total_tomans__range=(10, 4_999_999_995),
                        accepted_total_tomans__isnull=False,
                        amount_tomans__range=(10, 500_000_000),
                    )
                    | (
                        Q(
                            wallet__isnull=False,
                            booking__isnull=True,
                            deposit_policy="",
                            accepted_total_tomans__isnull=True,
                            amount_tomans__range=(100_000, 10_000_000),
                        )
                        & (
                            Q(purpose=Purpose.PERSONAL_TOP_UP, tenant__isnull=True)
                            | Q(purpose=Purpose.TENANT_TOP_UP, tenant__isnull=False)
                        )
                    )
                ),
                name="payment_intent_shape_ck",
            )
        ]


class PaymentAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    intent = models.ForeignKey(PaymentIntent, on_delete=models.PROTECT, related_name="attempts")
    method = models.CharField(max_length=7, choices=Method)
    provider = models.CharField(max_length=16, blank=True)
    profile = models.CharField(max_length=67, blank=True)
    merchant_namespace = models.CharField(max_length=64, blank=True)
    authority = models.CharField(max_length=96, null=True)
    gateway_unit = models.CharField(max_length=5, blank=True)
    gateway_amount = models.BigIntegerField(null=True)
    synthetic = models.BooleanField(default=False)
    callback_key = models.CharField(max_length=32, blank=True)
    callback_origin = models.CharField(max_length=255, blank=True)
    state = models.CharField(max_length=24, choices=State, default=State.CREATED)
    created_at = models.DateTimeField()
    initiated_at = models.DateTimeField(null=True)
    provider_expires_at = models.DateTimeField(null=True)
    redirect_until = models.DateTimeField(null=True)
    next_check_at = models.DateTimeField()
    claim = models.UUIDField(null=True)
    claimed_until = models.DateTimeField(null=True)
    checks = models.PositiveIntegerField(default=0)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["next_check_at", "id"],
                name="payment_attempt_due_idx",
                condition=Q(method=Method.GATEWAY)
                & ~Q(state__in=("FAILED", "CANCELLED", "VERIFIED")),
            ),
            models.Index(fields=["intent", "-created_at", "-id"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["intent"],
                condition=~Q(state__in=("FAILED", "CANCELLED", "VERIFIED")),
                name="payment_one_open_attempt",
            ),
            models.UniqueConstraint(
                fields=["merchant_namespace", "authority"], name="payment_authority_uq"
            ),
            models.CheckConstraint(
                condition=Q(state__in=State.values, revision__gte=1)
                & (
                    Q(claim__isnull=True, claimed_until__isnull=True)
                    | Q(claim__isnull=False, claimed_until__isnull=False)
                )
                & (
                    (
                        Q(
                            method=Method.GATEWAY,
                            gateway_unit__in=("IRR", "TOMAN"),
                            gateway_amount__range=(1, 5_000_000_000),
                            gateway_amount__isnull=False,
                        )
                        & ~Q(provider="")
                        & ~Q(profile="")
                        & ~Q(merchant_namespace="")
                        & ~Q(callback_key="")
                        & ~Q(callback_origin="")
                    )
                    | Q(
                        method=Method.WALLET,
                        provider="",
                        profile="",
                        merchant_namespace="",
                        authority__isnull=True,
                        gateway_unit="",
                        gateway_amount__isnull=True,
                        callback_key="",
                        callback_origin="",
                    )
                ),
                name="payment_attempt_shape_ck",
            ),
        ]


class PaymentReceipt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    attempt = models.OneToOneField(PaymentAttempt, on_delete=models.PROTECT, related_name="receipt")
    principal_tomans = models.BigIntegerField()
    merchant_namespace = models.CharField(max_length=64)
    external_reference = models.CharField(max_length=128, null=True)
    fee_gateway_units = models.BigIntegerField(null=True)
    verified_at = models.DateTimeField()
    next_apply_at = models.DateTimeField()
    apply_attempts = models.PositiveIntegerField(default=0)

    class Meta:
        default_permissions = ()
        indexes = [models.Index(fields=["next_apply_at", "id"])]
        constraints = [
            models.UniqueConstraint(
                fields=["merchant_namespace", "external_reference"],
                name="payment_external_transaction_uq",
            ),
            models.CheckConstraint(
                condition=Q(principal_tomans__range=(10, 500_000_000))
                & (Q(fee_gateway_units__isnull=True) | Q(fee_gateway_units__range=(0, 10**12))),
                name="payment_receipt_amount_ck",
            ),
        ]


class PaymentApplication(models.Model):
    receipt = models.OneToOneField(PaymentReceipt, on_delete=models.PROTECT, primary_key=True)
    intent = models.ForeignKey(PaymentIntent, on_delete=models.PROTECT)
    disposition = models.CharField(max_length=18, choices=Disposition)
    operation = models.OneToOneField("wallets.WalletOperation", on_delete=models.PROTECT)
    booking_event = models.OneToOneField(
        "bookings.BookingEvent", null=True, on_delete=models.PROTECT
    )
    recorded_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["intent"],
                condition=Q(disposition__in=("TOP_UP", "BOOKING")),
                name="payment_intended_application_uq",
            ),
            models.CheckConstraint(
                condition=Q(disposition="TOP_UP", booking_event__isnull=True)
                | Q(disposition__in=("BOOKING", "ALTERNATIVE_CREDIT"), booking_event__isnull=False),
                name="payment_application_shape_ck",
            ),
        ]


class PaymentCommand(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    key = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT)

    class Meta:
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=["actor", "key"], name="payment_replay_uq")]


class PaymentEvent(models.Model):
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT)
    state = models.CharField(max_length=24, choices=State)
    revision = models.PositiveBigIntegerField()
    recorded_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "revision"], name="payment_event_revision_uq"
            ),
        ]


class PaymentCallback(models.Model):
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT)
    signal = models.CharField(max_length=3)
    received_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["attempt", "signal"], name="payment_callback_once"),
            models.CheckConstraint(
                condition=Q(signal__in=("OK", "NOK")), name="payment_callback_signal_ck"
            ),
        ]


class ReconciliationCase(models.Model):
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name="cases")
    reason = models.CharField(max_length=40)
    opened_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["attempt", "reason"], name="payment_case_reason_uq"),
        ]


class PaymentNoticeIntent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    application = models.OneToOneField(PaymentApplication, on_delete=models.PROTECT)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    due_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    delivery_id = models.UUIDField(null=True)

    class Meta:
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["due_at", "id"],
                name="payment_notice_due_idx",
                condition=Q(delivery_id__isnull=True),
            )
        ]
