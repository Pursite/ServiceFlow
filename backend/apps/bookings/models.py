from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q

USER = settings.AUTH_USER_MODEL
MAX_TOTAL = 4_999_999_995
MIN_TOTAL = 10
DEPOSIT_POLICY = "TEN_PERCENT_V1"


class State(models.TextChoices):
    HELD = "HELD"
    CONFIRMED = "CONFIRMED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class AdmissionMode(models.TextChoices):
    LEGACY = "LEGACY"
    PREVIEW = "PREVIEW"
    CHECKOUT = "CHECKOUT"


class Party(models.TextChoices):
    CUSTOMER = "CUSTOMER"
    PROVIDER = "PROVIDER"


class ChangeType(models.TextChoices):
    CANCEL = "CANCEL"
    RESCHEDULE = "RESCHEDULE"


class ChangeState(models.TextChoices):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    EXPIRED = "EXPIRED"
    SUPERSEDED = "SUPERSEDED"


class FinancialAction(models.TextChoices):
    NONE = "NONE"
    RETURN_DEPOSIT = "RETURN_DEPOSIT"
    ALLOCATE_DEPOSIT = "ALLOCATE_DEPOSIT"
    RETURN_AND_COMPENSATE = "RETURN_AND_COMPENSATE"


class Booking(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT)
    staff_profile = models.ForeignKey("tenants.StaffProfile", on_delete=models.PROTECT)
    provider = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="provided_bookings")
    customer = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="customer_bookings")
    tenant_label = models.CharField(max_length=120)
    provider_label = models.CharField(max_length=120)
    customer_locale = models.CharField(max_length=2, default="fa")
    state = models.CharField(max_length=9, choices=State, default=State.HELD)
    created_at = models.DateTimeField()
    original_starts_at = models.DateTimeField()
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    hold_expires_at = models.DateTimeField()
    admission_mode = models.CharField(
        max_length=8, choices=AdmissionMode, default=AdmissionMode.PREVIEW
    )
    confirmed_at = models.DateTimeField(null=True)
    terminated_at = models.DateTimeField(null=True)
    revision = models.PositiveBigIntegerField(default=1)
    preparation_minutes = models.PositiveSmallIntegerField()
    duration_minutes = models.PositiveSmallIntegerField()
    trailing_minutes = models.PositiveSmallIntegerField()
    gap_minutes = models.PositiveSmallIntegerField()
    total_tomans = models.PositiveBigIntegerField()
    price_unit = models.CharField(max_length=5, default="TOMAN")
    deposit_policy = models.CharField(max_length=20, default=DEPOSIT_POLICY)
    verified_deposit_tomans = models.PositiveBigIntegerField(null=True)
    verified_receipt = models.UUIDField(null=True, unique=True)

    class Meta:
        permissions = [
            (
                "recover_provider_booking",
                "Can resolve a booking when the provider account is unavailable",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["id", "tenant", "staff_profile"], name="booking_scope_uq"
            ),
            models.UniqueConstraint(
                fields=["customer"], condition=Q(state=State.HELD), name="booking_one_customer_hold"
            ),
            models.CheckConstraint(
                condition=~Q(provider=F("customer"))
                & Q(
                    revision__gte=1,
                    total_tomans__range=(MIN_TOTAL, MAX_TOTAL),
                    price_unit="TOMAN",
                    deposit_policy=DEPOSIT_POLICY,
                    customer_locale__in=("fa", "en"),
                    duration_minutes__gte=1,
                    preparation_minutes__lte=180,
                    trailing_minutes__lte=180,
                    gap_minutes__lte=180,
                    trailing_minutes__gte=F("gap_minutes"),
                    duration_minutes__lte=1440 - F("preparation_minutes") - F("trailing_minutes"),
                    hold_expires_at__gt=F("created_at"),
                    hold_expires_at__lte=F("original_starts_at"),
                    ends_at__gt=F("starts_at"),
                ),
                name="booking_bounds_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        confirmed_at__isnull=True,
                        verified_receipt__isnull=True,
                        verified_deposit_tomans__isnull=True,
                    )
                    | Q(
                        confirmed_at__isnull=False,
                        confirmed_at__gte=F("created_at"),
                        confirmed_at__lt=F("hold_expires_at"),
                        verified_receipt__isnull=False,
                        verified_deposit_tomans__isnull=False,
                        verified_deposit_tomans__gt=0,
                        verified_deposit_tomans__lte=F("total_tomans"),
                    )
                )
                & (
                    Q(state=State.HELD, confirmed_at__isnull=True, terminated_at__isnull=True)
                    | Q(
                        state=State.CONFIRMED,
                        confirmed_at__isnull=False,
                        terminated_at__isnull=True,
                    )
                    | Q(
                        state=State.EXPIRED,
                        confirmed_at__isnull=True,
                        terminated_at__isnull=False,
                        terminated_at__gte=F("hold_expires_at"),
                    )
                    | (
                        Q(
                            state=State.CANCELLED,
                            terminated_at__isnull=False,
                            terminated_at__gte=F("created_at"),
                        )
                        & (Q(confirmed_at__isnull=True) | Q(terminated_at__gte=F("confirmed_at")))
                    )
                ),
                name="booking_state_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["customer", "starts_at", "id"], name="booking_customer_history_idx"
            ),
            models.Index(
                fields=["provider", "starts_at", "id"], name="booking_provider_history_idx"
            ),
            models.Index(fields=["tenant", "starts_at", "id"], name="booking_tenant_history_idx"),
            models.Index(
                fields=["tenant", "staff_profile", "starts_at", "id"],
                name="booking_staff_history_idx",
            ),
            models.Index(
                fields=["hold_expires_at", "id"],
                condition=Q(state=State.HELD),
                name="booking_hold_due_idx",
            ),
        ]


class BookingItem(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="items")
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, db_index=False)
    staff_profile = models.ForeignKey(
        "tenants.StaffProfile", on_delete=models.PROTECT, db_index=False
    )
    offering = models.ForeignKey("catalog.StaffService", on_delete=models.PROTECT)
    service = models.ForeignKey("catalog.Service", on_delete=models.PROTECT)
    position = models.PositiveSmallIntegerField()
    offering_revision = models.PositiveBigIntegerField()
    name = models.CharField(max_length=120)
    name_fa = models.CharField(max_length=120)
    description = models.CharField(max_length=1000, blank=True)
    description_fa = models.CharField(max_length=1000, blank=True)
    price_tomans = models.PositiveBigIntegerField()
    duration_minutes = models.PositiveSmallIntegerField()
    buffer_before_minutes = models.PositiveSmallIntegerField()
    buffer_after_minutes = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "position"], name="booking_item_position_uq"
            ),
            models.UniqueConstraint(
                fields=["booking", "offering"], name="booking_item_offering_uq"
            ),
            models.CheckConstraint(
                condition=Q(
                    position__range=(1, 5),
                    offering_revision__gte=1,
                    price_tomans__lte=999_999_999,
                    duration_minutes__range=(1, 720),
                    buffer_before_minutes__lte=180,
                    buffer_after_minutes__lte=180,
                )
                & ~Q(name="")
                & ~Q(name_fa=""),
                name="booking_item_bounds_ck",
            ),
        ]


def exclude_overlap(name, field, predicate):
    return ExclusionConstraint(
        name=name,
        expressions=[("user", RangeOperators.EQUAL), (field, RangeOperators.OVERLAPS)],
        condition=predicate,
    )


class BookingOccupancy(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="occupancy")
    user = models.ForeignKey(USER, on_delete=models.PROTECT)
    role = models.CharField(max_length=8, choices=Party)
    physical = DateTimeRangeField()
    separation = DateTimeRangeField(null=True)
    blocking = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["booking", "role"], name="booking_occupancy_role_uq"),
            models.CheckConstraint(
                condition=(
                    Q(role=Party.PROVIDER, separation__isnull=True)
                    | Q(role=Party.CUSTOMER, separation__isnull=False)
                ),
                name="booking_occupancy_role_ck",
            ),
            exclude_overlap("booking_physical_overlap", "physical", Q(blocking=True)),
            exclude_overlap(
                "booking_customer_spacing", "separation", Q(blocking=True, role=Party.CUSTOMER)
            ),
        ]


class BookingChangeRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="changes")
    kind = models.CharField(max_length=10, choices=ChangeType)
    proposer = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    counterparty = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    original_starts_at = models.DateTimeField()
    proposed_starts_at = models.DateTimeField(null=True)
    reason = models.CharField(max_length=240, blank=True)
    base_revision = models.PositiveBigIntegerField()
    created_at = models.DateTimeField()
    deadline = models.DateTimeField()
    state = models.CharField(max_length=10, choices=ChangeState, default=ChangeState.PENDING)
    decided_at = models.DateTimeField(null=True)
    decided_by = models.ForeignKey(USER, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["id", "booking"], name="booking_change_scope_uq"),
            models.UniqueConstraint(
                fields=["booking"],
                condition=Q(state=ChangeState.PENDING),
                name="booking_one_pending_change",
            ),
            models.CheckConstraint(
                condition=Q(deadline__gt=F("created_at"), base_revision__gte=1)
                & ~Q(proposer=F("counterparty"))
                & (
                    Q(kind=ChangeType.CANCEL, proposed_starts_at__isnull=True)
                    | (
                        Q(kind=ChangeType.RESCHEDULE, proposed_starts_at__isnull=False)
                        & ~Q(proposed_starts_at=F("original_starts_at"))
                    )
                )
                & (
                    Q(state=ChangeState.PENDING, decided_at__isnull=True, decided_by__isnull=True)
                    | (
                        Q(decided_at__isnull=False, decided_at__gte=F("created_at"))
                        & (
                            Q(
                                state__in=(ChangeState.ACCEPTED, ChangeState.REJECTED),
                                decided_by=F("counterparty"),
                                decided_by__isnull=False,
                            )
                            | Q(
                                state=ChangeState.WITHDRAWN,
                                decided_by=F("proposer"),
                                decided_by__isnull=False,
                            )
                            | Q(
                                state__in=(ChangeState.EXPIRED, ChangeState.SUPERSEDED),
                                decided_by__isnull=True,
                            )
                        )
                    )
                ),
                name="booking_change_shape_ck",
            ),
        ]
        indexes = [
            models.Index(fields=["booking", "created_at", "id"], name="booking_change_history_idx"),
            models.Index(
                fields=["deadline", "id"],
                condition=Q(state=ChangeState.PENDING),
                name="booking_change_due_idx",
            ),
        ]


class BookingEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(USER, on_delete=models.PROTECT, null=True, related_name="+")
    change = models.ForeignKey(BookingChangeRequest, on_delete=models.PROTECT, null=True)
    kind = models.CharField(max_length=40)
    recorded_at = models.DateTimeField()
    actor_locale = models.CharField(max_length=2, default="fa")
    revision = models.PositiveBigIntegerField()
    previous_state = models.CharField(max_length=9, blank=True)
    next_state = models.CharField(max_length=9, choices=State)
    previous_start = models.DateTimeField(null=True)
    next_start = models.DateTimeField()
    financial_action = models.CharField(
        max_length=24, choices=FinancialAction, default=FinancialAction.NONE
    )
    receipt_reference = models.UUIDField(null=True, unique=True)
    # The receipt may need reconciliation without creating a confirmed booking.
    receipt_amount_tomans = models.PositiveBigIntegerField(null=True)
    request_key = models.UUIDField(null=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)
    correlation_id = models.UUIDField(default=uuid4)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "revision"],
                condition=~Q(kind="confirmation_reconciliation_required"),
                name="booking_lifecycle_revision_uq",
            ),
            models.UniqueConstraint(
                fields=["actor", "request_key"], name="booking_command_replay_uq"
            ),
            models.CheckConstraint(
                condition=(
                    Q(request_key__isnull=True, request_fingerprint="")
                    | (
                        Q(request_key__isnull=False, actor__isnull=False)
                        & ~Q(request_fingerprint="")
                    )
                )
                & (
                    Q(receipt_reference__isnull=True, receipt_amount_tomans__isnull=True)
                    | Q(
                        receipt_reference__isnull=False,
                        receipt_amount_tomans__isnull=False,
                        receipt_amount_tomans__gt=0,
                    )
                ),
                name="booking_event_binding_ck",
            ),
        ]
        indexes = [
            models.Index(fields=["booking", "recorded_at", "id"], name="booking_event_timeline_idx")
        ]


class NoticeState(models.TextChoices):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    SKIPPED = "SKIPPED"


class BookingNoticeIntent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    event = models.ForeignKey(BookingEvent, on_delete=models.PROTECT, related_name="notices")
    recipient = models.ForeignKey(USER, on_delete=models.PROTECT, related_name="+")
    locale = models.CharField(max_length=2)
    deadline = models.DateTimeField()
    next_attempt_at = models.DateTimeField()
    state = models.CharField(max_length=7, choices=NoticeState, default=NoticeState.PENDING)
    delivery_id = models.UUIDField(null=True, unique=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["event", "recipient"], name="booking_notice_recipient_uq"
            ),
            models.CheckConstraint(
                condition=Q(locale__in=("en", "fa"))
                & (
                    Q(state=NoticeState.QUEUED, delivery_id__isnull=False)
                    | Q(
                        state__in=(NoticeState.PENDING, NoticeState.SKIPPED),
                        delivery_id__isnull=True,
                    )
                ),
                name="booking_notice_state_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "id"],
                condition=Q(state=NoticeState.PENDING),
                name="booking_notice_due_idx",
            )
        ]
