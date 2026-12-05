from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.common.contacts import IRAN_MOBILE_PATTERN

from .managers import UserManager

DIGEST_LENGTH = 64
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
KEY_ID_LENGTH = 32


class User(AbstractUser):
    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = []

    email = models.EmailField(null=True, blank=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    email_confirmation_expires_at = models.DateTimeField(null=True, blank=True)
    phone_number = models.CharField(max_length=16, null=True, blank=True)
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    security_version = models.PositiveBigIntegerField(default=1)
    retired_at = models.DateTimeField(null=True, blank=True)

    objects = UserManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("email"), condition=Q(email__isnull=False), name="accounts_user_email_ci_uniq"
            ),
            models.UniqueConstraint(
                fields=["phone_number"],
                condition=Q(phone_number__isnull=False),
                name="accounts_user_phone_uniq",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        email__isnull=True,
                        email_verified_at__isnull=True,
                        email_confirmation_expires_at__isnull=True,
                    )
                    | (
                        Q(email__isnull=False, email=Lower(Trim("email")), email__contains="@")
                        & (
                            Q(email_confirmation_expires_at__isnull=True)
                            | Q(email_verified_at__isnull=True)
                        )
                    )
                ),
                name="accounts_user_email_state_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(phone_number__isnull=True, phone_verified_at__isnull=True)
                    | Q(
                        phone_number__isnull=False,
                        phone_number__regex=IRAN_MOBILE_PATTERN,
                        phone_verified_at__isnull=False,
                    )
                ),
                name="accounts_user_phone_state_ck",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(retired_at__isnull=True)
                        & (
                            Q(is_staff=True)
                            | Q(email__isnull=False)
                            | Q(phone_number__isnull=False)
                        )
                    )
                    | Q(
                        retired_at__isnull=False,
                        is_staff=False,
                        is_superuser=False,
                        email__isnull=True,
                        phone_number__isnull=True,
                    )
                ),
                name="accounts_user_identity_state_ck",
            ),
            models.CheckConstraint(
                condition=Q(is_superuser=False) | Q(is_staff=True),
                name="accounts_user_superuser_staff_ck",
            ),
            models.CheckConstraint(
                condition=Q(security_version__gte=1), name="accounts_user_security_version_ck"
            ),
        ]

    @property
    def has_verified_email(self):
        return self.email is not None and self.email_verified_at is not None

    @property
    def has_permanent_email(self):
        return self.email is not None and self.email_confirmation_expires_at is None

    def password_recovery_contact(self, purpose):
        if (
            not self.is_active
            or self.is_staff
            or self.is_superuser
            or self.retired_at is not None
            or self.email_confirmation_expires_at is not None
            or not self.has_usable_password()
        ):
            return None
        if purpose == RecoveryPurpose.EMAIL and self.has_verified_email:
            return self.email
        if purpose == RecoveryPurpose.PHONE and self.has_verified_phone:
            return self.phone_number
        return None

    @property
    def has_verified_phone(self):
        return self.phone_number is not None and self.phone_verified_at is not None

    @property
    def is_profile_complete(self):
        return bool(self.first_name.strip() and self.last_name.strip() and self.has_verified_phone)

    def _get_session_auth_hash(self, secret=None):
        # Django's fallback-secret logic calls this method with each fallback key.
        return salted_hmac(
            "apps.accounts.User.session_auth",
            f"{self.password}:{self.security_version}:{self.retired_at is not None}",
            secret=secret,
            algorithm="sha256",
        ).hexdigest()


class Channel(models.TextChoices):
    EMAIL = "email", "Email"
    SMS = "sms", "SMS"


class ChallengePurpose(models.TextChoices):
    CONFIRM_EMAIL = "confirm_email", "Confirm reserved email"
    RECLAIM_EMAIL = "reclaim_email", "Reclaim reserved email"
    CHANGE_EMAIL = "change_email", "Attach or replace email"
    PHONE_LOGIN = "phone_login", "Phone login"
    CHANGE_PHONE = "change_phone", "Attach or replace phone"
    REAUTH_PHONE = "reauth_phone", "Phone reauthentication"
    SUPPORT_ELEVATION = "support_elevation", "Support elevation"


class RecoveryPurpose(models.TextChoices):
    EMAIL = "reset_password_email", "Recover password by verified email"
    PHONE = "reset_password_phone", "Recover password by verified phone"


VERIFY_EMAIL_OWNER = "verify_email_owner"
RECEIPT_PURPOSES = [
    *ChallengePurpose.choices,
    *RecoveryPurpose.choices,
    (VERIFY_EMAIL_OWNER, "Verify current email ownership"),
]


class ProofPurpose(models.TextChoices):
    CHANGE_PHONE = "change_phone", "Attach or replace phone"
    CHANGE_EMAIL = "change_email", "Attach or replace email"
    SET_PASSWORD = "set_password", "Set password"
    RESET_EMAIL = "reset_email", "Complete password reset by email"
    RESET_PHONE = "reset_phone", "Complete password reset by phone"


PUBLIC_REAUTH_PURPOSES = (ProofPurpose.CHANGE_PHONE, ProofPurpose.SET_PASSWORD)
LEGACY_REAUTH_PURPOSES = (
    ProofPurpose.CHANGE_PHONE,
    ProofPurpose.CHANGE_EMAIL,
    ProofPurpose.SET_PASSWORD,
)


class ChallengeState(models.TextChoices):
    OPEN = "open", "Open"
    CONSUMED = "consumed", "Consumed"
    EXHAUSTED = "exhausted", "Exhausted"
    SUPERSEDED = "superseded", "Superseded"
    EXPIRED = "expired", "Expired"
    CANCELLED = "cancelled", "Cancelled"


EMAIL_PURPOSES = (
    ChallengePurpose.CONFIRM_EMAIL,
    ChallengePurpose.RECLAIM_EMAIL,
    ChallengePurpose.CHANGE_EMAIL,
)
SMS_PURPOSES = (
    ChallengePurpose.PHONE_LOGIN,
    ChallengePurpose.CHANGE_PHONE,
    ChallengePurpose.REAUTH_PHONE,
)


class OTPChallenge(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    channel = models.CharField(max_length=5, choices=Channel)
    purpose = models.CharField(max_length=24, choices=ChallengePurpose)
    destination_digest = models.CharField(max_length=DIGEST_LENGTH, editable=False)
    session_digest = models.CharField(max_length=DIGEST_LENGTH, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )
    security_version = models.PositiveBigIntegerField(null=True, blank=True)
    reservation_expires_at = models.DateTimeField(null=True, blank=True)
    proof_purpose = models.CharField(
        max_length=16,
        choices=[(purpose.value, purpose.label) for purpose in LEGACY_REAUTH_PURPOSES],
        blank=True,
    )
    # Retained for an authorized resend, including a bounded expiry-only grace window.
    destination_ciphertext = models.BinaryField(null=True, editable=False)
    destination_nonce = models.BinaryField(max_length=12, null=True, editable=False)
    destination_key_id = models.CharField(max_length=KEY_ID_LENGTH, null=True, editable=False)
    code_digest = models.CharField(max_length=DIGEST_LENGTH, editable=False)
    code_key_id = models.CharField(max_length=KEY_ID_LENGTH, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    resend_deadline_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    state = models.CharField(max_length=12, choices=ChallengeState, default=ChallengeState.OPEN)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["purpose", "destination_digest", "session_digest"],
                condition=Q(state=ChallengeState.OPEN),
                name="accounts_otp_open_scope_uniq",
            ),
            models.CheckConstraint(
                condition=Q(
                    destination_digest__regex=DIGEST_PATTERN,
                    session_digest__regex=DIGEST_PATTERN,
                    code_digest__regex=DIGEST_PATTERN,
                ),
                name="accounts_otp_digest_format_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(channel=Channel.EMAIL, purpose__in=EMAIL_PURPOSES)
                    | Q(channel=Channel.SMS, purpose__in=SMS_PURPOSES)
                ),
                name="accounts_otp_channel_purpose_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(user__isnull=True, security_version__isnull=True)
                    | Q(user__isnull=False, security_version__isnull=False, security_version__gte=1)
                )
                & (
                    Q(purpose=ChallengePurpose.PHONE_LOGIN, user__isnull=True)
                    | (~Q(purpose=ChallengePurpose.PHONE_LOGIN) & Q(user__isnull=False))
                ),
                name="accounts_otp_user_binding_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        purpose__in=(
                            ChallengePurpose.CONFIRM_EMAIL,
                            ChallengePurpose.RECLAIM_EMAIL,
                        ),
                        reservation_expires_at__isnull=False,
                        expires_at__lte=F("reservation_expires_at"),
                    )
                    | (
                        ~Q(
                            purpose__in=(
                                ChallengePurpose.CONFIRM_EMAIL,
                                ChallengePurpose.RECLAIM_EMAIL,
                            )
                        )
                        & Q(reservation_expires_at__isnull=True)
                    )
                ),
                name="accounts_otp_reservation_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        purpose=ChallengePurpose.REAUTH_PHONE,
                        proof_purpose__in=[purpose.value for purpose in LEGACY_REAUTH_PURPOSES],
                    )
                    | (~Q(purpose=ChallengePurpose.REAUTH_PHONE) & Q(proof_purpose=""))
                ),
                name="accounts_otp_proof_purpose_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    max_attempts__gte=1, max_attempts__lte=5, attempts__lte=F("max_attempts")
                )
                & (~Q(state=ChallengeState.OPEN) | Q(attempts__lt=F("max_attempts")))
                & (~Q(state=ChallengeState.EXHAUSTED) | Q(attempts=F("max_attempts"))),
                name="accounts_otp_attempts_ck",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("created_at"))
                & (Q(closed_at__isnull=True) | Q(closed_at__gte=F("created_at"))),
                name="accounts_otp_timestamps_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        purpose__in=(ChallengePurpose.CHANGE_PHONE, ChallengePurpose.CHANGE_EMAIL),
                        resend_deadline_at__isnull=False,
                        expires_at__lte=F("resend_deadline_at"),
                    )
                    | (
                        ~Q(
                            purpose__in=(
                                ChallengePurpose.CHANGE_PHONE,
                                ChallengePurpose.CHANGE_EMAIL,
                            )
                        )
                        & Q(resend_deadline_at__isnull=True)
                    )
                ),
                name="accounts_otp_resend_deadline_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        state=ChallengeState.OPEN,
                        closed_at__isnull=True,
                        destination_ciphertext__isnull=False,
                        destination_nonce__isnull=False,
                        destination_key_id__isnull=False,
                    )
                    | Q(
                        state=ChallengeState.EXPIRED,
                        closed_at__isnull=False,
                        resend_deadline_at__isnull=False,
                        destination_ciphertext__isnull=False,
                        destination_nonce__isnull=False,
                        destination_key_id__isnull=False,
                    )
                    | Q(
                        state__in=[
                            state for state in ChallengeState.values if state != ChallengeState.OPEN
                        ],
                        closed_at__isnull=False,
                        destination_ciphertext__isnull=True,
                        destination_nonce__isnull=True,
                        destination_key_id__isnull=True,
                    )
                ),
                name="accounts_otp_lifecycle_ck",
            ),
        ]
        indexes = [
            models.Index(fields=["expires_at"], name="acct_otp_expiry_idx"),
            models.Index(
                fields=["channel", "destination_digest"],
                condition=Q(state=ChallengeState.OPEN),
                name="acct_otp_open_destination_idx",
            ),
        ]


class ReauthenticationProof(models.Model):
    digest = models.CharField(max_length=DIGEST_LENGTH, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    session_digest = models.CharField(max_length=DIGEST_LENGTH, editable=False)
    security_version = models.PositiveBigIntegerField()
    purpose = models.CharField(max_length=16, choices=ProofPurpose)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(digest__regex=DIGEST_PATTERN, session_digest__regex=DIGEST_PATTERN),
                name="accounts_proof_digest_format_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    security_version__gte=1,
                    purpose__in=ProofPurpose.values,
                    expires_at__gt=F("created_at"),
                )
                & (
                    Q(consumed_at__isnull=True)
                    | Q(consumed_at__gte=F("created_at"), consumed_at__lt=F("expires_at"))
                ),
                name="accounts_proof_bounds_ck",
            ),
        ]
        indexes = [models.Index(fields=["expires_at"], name="acct_proof_expiry_idx")]


class RateLimitBucket(models.Model):
    scope = models.CharField(max_length=40)
    key_digest = models.CharField(max_length=DIGEST_LENGTH, editable=False)
    window_start = models.DateTimeField()
    counter = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "key_digest", "window_start"], name="accounts_rate_bucket_uniq"
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("window_start")), name="accounts_rate_window_ck"
            ),
            models.CheckConstraint(
                condition=Q(key_digest__regex=DIGEST_PATTERN),
                name="accounts_rate_digest_format_ck",
            ),
        ]
        indexes = [models.Index(fields=["expires_at"], name="acct_rate_expiry_idx")]


class DeliveryState(models.TextChoices):
    QUEUED = "queued", "Queued"
    CLAIMED = "claimed", "Claimed before provider call"
    SEND_STARTED = "send_started", "Provider call may have started"
    ACCEPTED = "accepted", "Provider accepted"
    FAILED = "failed", "Failed"
    UNKNOWN = "unknown", "Provider acceptance unknown"
    CANCELLED = "cancelled", "Cancelled"
    EXPIRED = "expired", "Expired"


class DeliveryKind(models.TextChoices):
    OTP = "otp", "OTP"
    SECURITY_NOTICE = "security_notice", "Security notice"


TERMINAL_DELIVERY_STATES = (
    DeliveryState.ACCEPTED,
    DeliveryState.FAILED,
    DeliveryState.UNKNOWN,
    DeliveryState.CANCELLED,
    DeliveryState.EXPIRED,
)
WORKER_DELIVERY_STATES = (DeliveryState.CLAIMED, DeliveryState.SEND_STARTED)


class AuthenticationDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    challenge = models.OneToOneField(OTPChallenge, null=True, blank=True, on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    kind = models.CharField(max_length=16, choices=DeliveryKind)
    channel = models.CharField(max_length=5, choices=Channel)
    template = models.CharField(max_length=48)
    payload_ciphertext = models.BinaryField(null=True, editable=False)
    payload_nonce = models.BinaryField(max_length=12, null=True, editable=False)
    payload_key_id = models.CharField(max_length=KEY_ID_LENGTH, null=True, editable=False)
    state = models.CharField(max_length=12, choices=DeliveryState, default=DeliveryState.QUEUED)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    provider_route = models.CharField(max_length=48, blank=True)
    provider_idempotent = models.BooleanField(default=False)
    idempotency_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    next_attempt_at = models.DateTimeField(default=timezone.now)
    dispatch_token = models.UUIDField(null=True, blank=True, editable=False)
    dispatch_lease_until = models.DateTimeField(null=True, blank=True)
    worker_claim_token = models.UUIDField(null=True, blank=True, editable=False)
    worker_lease_until = models.DateTimeField(null=True, blank=True)
    send_started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    outcome_code = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind=DeliveryKind.OTP, challenge__isnull=False)
                    | Q(kind=DeliveryKind.SECURITY_NOTICE, challenge__isnull=True)
                )
                & Q(channel__in=Channel.values),
                name="accounts_delivery_kind_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        state__in=(DeliveryState.QUEUED, *WORKER_DELIVERY_STATES),
                        finished_at__isnull=True,
                        outcome_code="",
                        payload_ciphertext__isnull=False,
                        payload_nonce__isnull=False,
                        payload_key_id__isnull=False,
                    )
                    | (
                        Q(
                            state__in=TERMINAL_DELIVERY_STATES,
                            finished_at__isnull=False,
                            payload_ciphertext__isnull=True,
                            payload_nonce__isnull=True,
                            payload_key_id__isnull=True,
                        )
                        & ~Q(outcome_code="")
                    )
                ),
                name="accounts_delivery_lifecycle_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        state__in=WORKER_DELIVERY_STATES,
                        worker_claim_token__isnull=False,
                        worker_lease_until__isnull=False,
                        dispatch_token__isnull=True,
                        dispatch_lease_until__isnull=True,
                    )
                    | (
                        ~Q(state__in=WORKER_DELIVERY_STATES)
                        & Q(worker_claim_token__isnull=True, worker_lease_until__isnull=True)
                    )
                )
                & (
                    Q(dispatch_token__isnull=True, dispatch_lease_until__isnull=True)
                    | Q(
                        state=DeliveryState.QUEUED,
                        dispatch_token__isnull=False,
                        dispatch_lease_until__isnull=False,
                    )
                ),
                name="accounts_delivery_lease_ck",
            ),
            models.CheckConstraint(
                condition=Q(attempt_count__lte=3)
                & (
                    Q(attempt_count=0, provider_route="", provider_idempotent=False)
                    | (Q(attempt_count__gte=1) & ~Q(provider_route=""))
                )
                & (
                    (
                        Q(
                            state=DeliveryState.SEND_STARTED,
                            send_started_at__isnull=False,
                            attempt_count__gte=1,
                        )
                        & ~Q(provider_route="")
                    )
                    | (~Q(state=DeliveryState.SEND_STARTED) & Q(send_started_at__isnull=True))
                ),
                name="accounts_delivery_send_ck",
            ),
            models.CheckConstraint(
                condition=(
                    Q(provider_idempotent=False, idempotency_expires_at__isnull=True)
                    | Q(
                        provider_idempotent=True,
                        idempotency_expires_at__isnull=False,
                        idempotency_expires_at__gt=F("created_at"),
                    )
                ),
                name="accounts_delivery_idempotency_ck",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("created_at"))
                & (Q(finished_at__isnull=True) | Q(finished_at__gte=F("created_at"))),
                name="accounts_delivery_timestamps_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at"],
                condition=Q(state=DeliveryState.QUEUED),
                name="acct_delivery_due_idx",
            ),
            models.Index(
                fields=["worker_lease_until"],
                condition=Q(state__in=WORKER_DELIVERY_STATES),
                name="acct_delivery_lease_idx",
            ),
            models.Index(fields=["expires_at"], name="acct_delivery_expiry_idx"),
        ]


class SecurityAuditEvent(models.Model):
    event = models.CharField(max_length=48)
    outcome = models.CharField(max_length=32)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    request_id = models.UUIDField(null=True, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    purpose = models.CharField(max_length=32, blank=True)

    class Meta:
        indexes = [models.Index(fields=["created_at"], name="acct_audit_created_idx")]


class SecurityRuntimeState(models.Model):
    """Durable fence for one ready Security Redis epoch."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    epoch = models.UUIDField(null=True, editable=False)
    redis_run_id = models.CharField(max_length=40, blank=True, editable=False)
    activated_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="accounts_security_singleton_ck"),
            models.CheckConstraint(
                condition=(
                    Q(epoch__isnull=True, redis_run_id="", activated_at__isnull=True)
                    | (
                        Q(epoch__isnull=False, activated_at__isnull=False)
                        & Q(redis_run_id__regex=r"^[0-9a-f]{40}$")
                    )
                ),
                name="accounts_security_epoch_state_ck",
            ),
        ]


class SecurityAdmission(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    epoch = models.UUIDField(editable=False)
    operation = models.CharField(max_length=16)
    admitted_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    dimensions = models.JSONField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(operation__in=("issue", "verify", "password")),
                name="accounts_admission_operation_ck",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("admitted_at")),
                name="accounts_admission_window_ck",
            ),
        ]
        indexes = [models.Index(fields=["expires_at"], name="acct_admission_expiry_idx")]


class OtpRedemptionReceipt(models.Model):
    challenge_id = models.UUIDField(primary_key=True, editable=False)
    purpose = models.CharField(max_length=24, choices=RECEIPT_PURPOSES)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(purpose__in=[value for value, _ in RECEIPT_PURPOSES]),
                name="accounts_receipt_purpose_ck",
            ),
        ]
        indexes = [models.Index(fields=["recorded_at"], name="acct_receipt_recorded_idx")]


class PhoneOwnershipRevision(models.Model):
    phone_digest = models.CharField(max_length=DIGEST_LENGTH, primary_key=True, editable=False)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(phone_digest__regex=DIGEST_PATTERN, revision__gte=1),
                name="accounts_phone_revision_ck",
            ),
        ]


class OwnerIdentity(models.Model):
    class Status(models.TextChoices):
        PENDING_REVIEW = "PENDING_REVIEW"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"
        REQUIRES_RESUBMISSION = "REQUIRES_RESUBMISSION"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.CASCADE
    )
    status = models.CharField(max_length=24, choices=Status, default=Status.PENDING_REVIEW)
    revision = models.PositiveBigIntegerField(default=1)
    envelope_version = models.PositiveSmallIntegerField(default=1)
    key_id = models.CharField(max_length=32)
    nonce = models.BinaryField(max_length=12)
    ciphertext = models.BinaryField(max_length=26)
    submitted_at = models.DateTimeField()
    reviewed_at = models.DateTimeField(null=True)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    decision_reason = models.CharField(max_length=32, blank=True, default="")

    class Meta:
        default_permissions = ()
        permissions = [("review_owner_identity", "Can review submitted owner identity details")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    status__in=("PENDING_REVIEW", "APPROVED", "REJECTED", "REQUIRES_RESUBMISSION"),
                    revision__gte=1,
                    envelope_version=1,
                ),
                name="acct_owner_identity_state_ck",
            ),
        ]


class OwnerIdentityReviewAudit(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    revision = models.PositiveBigIntegerField()
    outcome = models.CharField(max_length=24)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()


class SupportGrantStatus(models.TextChoices):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"
    REVOKED = "REVOKED"


class PlatformSupportGrant(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.PROTECT
    )
    status = models.CharField(max_length=8, choices=SupportGrantStatus)
    revision = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=SupportGrantStatus.values, revision__gte=1),
                name="accounts_support_grant_shape_ck",
            )
        ]


class PlatformSupportGrantEvent(models.Model):
    grant = models.ForeignKey(PlatformSupportGrant, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    revision = models.PositiveBigIntegerField()
    previous_status = models.CharField(max_length=8, blank=True)
    status = models.CharField(max_length=8, choices=SupportGrantStatus)
    occurred_at = models.DateTimeField()
    correlation_id = models.UUIDField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["grant", "revision"], name="accounts_support_history_uq"
            ),
            models.CheckConstraint(
                condition=Q(revision=1, previous_status="", status=SupportGrantStatus.ACTIVE)
                | (
                    Q(
                        revision__gt=1,
                        previous_status__in=SupportGrantStatus.values,
                        status__in=SupportGrantStatus.values,
                    )
                    & ~Q(previous_status=F("status"))
                ),
                name="accounts_support_history_shape_ck",
            ),
        ]


class OwnerAuthenticator(models.Model):
    owner = models.OneToOneField(User, primary_key=True, on_delete=models.PROTECT)
    ciphertext = models.BinaryField()
    key_id = models.CharField(max_length=32)
    nonce = models.BinaryField(max_length=12)
    generation = models.PositiveBigIntegerField(default=1)
    last_step = models.PositiveBigIntegerField()
    enrolled_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(generation__gte=1), name="accounts_owner_factor_generation_ck"
            ),
        ]


class SupportAssignmentPreference(models.Model):
    grant = models.OneToOneField(
        PlatformSupportGrant,
        primary_key=True,
        on_delete=models.PROTECT,
        related_name="assignment_preference",
    )
    accepting_tickets = models.BooleanField(default=True)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(revision__gte=1), name="accounts_assignment_preference_revision_ck"
            ),
        ]


class OwnerCommandReceipt(models.Model):
    """Retry identity and the safe result of a completed owner command."""

    owner = models.ForeignKey(User, on_delete=models.PROTECT)
    key = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    result = models.JSONField()
    created_at = models.DateTimeField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "key"], name="accounts_owner_command_replay_uq"
            ),
        ]
