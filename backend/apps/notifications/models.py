from uuid import uuid4

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .contracts import DeliveryOutcome

MAX_ATTEMPTS = 3


class Channel(models.TextChoices):
    EMAIL = "email", "Email"
    SMS = "sms", "SMS"


class Locale(models.TextChoices):
    ENGLISH = "en", "English"
    PERSIAN = "fa", "Persian"
    LEGACY_UNKNOWN = "und", "Unknown historical locale"


class State(models.TextChoices):
    QUEUED = "queued", "Queued"
    CLAIMED = "claimed", "Claimed"
    SENDING = "sending", "Submission started"
    ACCEPTED = "accepted", "Provider accepted"
    FAILED = "failed", "Failed"
    UNKNOWN = "unknown", "Provider acceptance unknown"
    CANCELLED = "cancelled", "Cancelled"
    EXPIRED = "expired", "Expired"


TERMINAL_STATES = (State.ACCEPTED, State.FAILED, State.UNKNOWN, State.CANCELLED, State.EXPIRED)
CLAIMED_STATES = (State.CLAIMED, State.SENDING)
LIVE_STATES = (State.QUEUED, *CLAIMED_STATES)


class NotificationDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    channel = models.CharField(max_length=5, choices=Channel)
    template = models.CharField(max_length=48)
    locale = models.CharField(max_length=3, choices=Locale)
    correlation_id = models.UUIDField(null=True, blank=True, db_index=True)
    guard_ref = models.UUIDField(null=True, blank=True)
    provider_route = models.CharField(max_length=48, blank=True)
    envelope_version = models.PositiveSmallIntegerField(null=True, editable=False)
    key_id = models.CharField(max_length=32, null=True, editable=False)
    nonce = models.BinaryField(max_length=12, null=True, editable=False)
    ciphertext = models.BinaryField(null=True, editable=False)
    state = models.CharField(max_length=12, choices=State, default=State.QUEUED)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    next_attempt_at = models.DateTimeField(default=timezone.now)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    dispatch_token = models.UUIDField(null=True, editable=False)
    dispatch_until = models.DateTimeField(null=True, editable=False)
    worker_token = models.UUIDField(null=True, editable=False)
    worker_until = models.DateTimeField(null=True, editable=False)
    finished_at = models.DateTimeField(null=True, editable=False)
    outcome_code = models.CharField(max_length=40, blank=True)
    is_legacy = models.BooleanField(default=False, editable=False)
    historical_attempt_count = models.PositiveSmallIntegerField(null=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(channel__in=Channel.values), name="notif_channel_ck"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        is_legacy=False,
                        locale__in=(Locale.ENGLISH, Locale.PERSIAN),
                        historical_attempt_count__isnull=True,
                    )
                    | Q(
                        is_legacy=True,
                        locale=Locale.LEGACY_UNKNOWN,
                        state__in=TERMINAL_STATES,
                        guard_ref__isnull=True,
                        historical_attempt_count__isnull=False,
                    )
                ),
                name="notif_locale_origin_ck",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(
                            state__in=LIVE_STATES,
                            ciphertext__isnull=False,
                            nonce__isnull=False,
                            envelope_version__isnull=False,
                            key_id__isnull=False,
                            finished_at__isnull=True,
                        )
                        & ~Q(key_id="")
                        & ~Q(provider_route="")
                    )
                    | (
                        Q(
                            state__in=TERMINAL_STATES,
                            ciphertext__isnull=True,
                            nonce__isnull=True,
                            envelope_version__isnull=True,
                            key_id__isnull=True,
                        )
                        & ~Q(outcome_code="")
                        & (Q(finished_at__isnull=False) | Q(is_legacy=True))
                    )
                ),
                name="notif_payload_lifecycle_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(dispatch_token__isnull=True, dispatch_until__isnull=True)
                    | Q(
                        state=State.QUEUED,
                        dispatch_token__isnull=False,
                        dispatch_until__isnull=False,
                    )
                )
                & (
                    Q(
                        state__in=CLAIMED_STATES,
                        worker_token__isnull=False,
                        worker_until__isnull=False,
                    )
                    | (
                        ~Q(state__in=CLAIMED_STATES)
                        & Q(worker_token__isnull=True, worker_until__isnull=True)
                    )
                ),
                name="notif_leases_ck",
            ),
            models.CheckConstraint(
                condition=Q(attempt_count__lte=MAX_ATTEMPTS)
                & (~Q(state=State.SENDING) | Q(attempt_count__gte=1)),
                name="notif_attempt_limit_ck",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("created_at"))
                & (Q(finished_at__isnull=True) | Q(finished_at__gte=F("created_at"))),
                name="notif_time_order_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "created_at"],
                condition=Q(state=State.QUEUED),
                name="notif_due_idx",
            ),
            models.Index(
                fields=["worker_until"],
                condition=Q(state__in=CLAIMED_STATES),
                name="notif_worker_lease_idx",
            ),
            models.Index(
                fields=["expires_at"],
                condition=Q(state__in=LIVE_STATES),
                name="notif_live_expiry_idx",
            ),
            models.Index(
                fields=["finished_at"],
                condition=Q(state__in=TERMINAL_STATES, is_legacy=False),
                name="notif_cleanup_idx",
            ),
        ]


class NotificationDedupe(models.Model):
    key = models.UUIDField(primary_key=True, editable=False)
    delivery_id = models.UUIDField(editable=False)
    fingerprint_version = models.PositiveSmallIntegerField(editable=False)
    key_id = models.CharField(max_length=32, editable=False)
    digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    digest__regex=r"^[0-9a-f]{64}$",
                    key_id__regex=r"^[A-Za-z0-9_-]{1,32}$",
                    fingerprint_version__gte=1,
                ),
                name="notif_fingerprint_ck",
            )
        ]


class DeliveryAttempt(models.Model):
    delivery = models.ForeignKey(
        NotificationDelivery, related_name="attempts", on_delete=models.CASCADE
    )
    number = models.PositiveSmallIntegerField()
    provider_route = models.CharField(max_length=48)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True)
    outcome = models.CharField(
        max_length=24, choices=[(item.value, item.name) for item in DeliveryOutcome], blank=True
    )
    retryable = models.BooleanField(default=False)
    idempotency_key = models.UUIDField(null=True)
    idempotency_until = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["delivery", "number"], name="notif_attempt_number_uniq"
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1, number__lte=MAX_ATTEMPTS), name="notif_attempt_number_ck"
            ),
            models.CheckConstraint(
                condition=(
                    Q(completed_at__isnull=True, outcome="", retryable=False)
                    | Q(
                        completed_at__isnull=False,
                        completed_at__gte=F("started_at"),
                        outcome__in=[item.value for item in DeliveryOutcome],
                    )
                )
                & (
                    ~Q(retryable=True)
                    | Q(outcome__in=(DeliveryOutcome.RETRYABLE_REJECTION, DeliveryOutcome.UNKNOWN))
                ),
                name="notif_attempt_outcome_ck",
            ),
            models.CheckConstraint(
                condition=Q(idempotency_key__isnull=True, idempotency_until__isnull=True)
                | Q(
                    idempotency_key__isnull=False,
                    idempotency_until__isnull=False,
                    idempotency_until__gt=F("started_at"),
                ),
                name="notif_attempt_idempotency_ck",
            ),
        ]
