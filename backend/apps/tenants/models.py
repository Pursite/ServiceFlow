from uuid import uuid4

from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.common.contacts import IRAN_CONTACT_PATTERN, IRAN_MOBILE_PATTERN
from apps.locations.selectors import IRAN_TIMEZONE

from .demo_ids import DEMO_IDS

USER = settings.AUTH_USER_MODEL
PROTECT = models.PROTECT
NONBLANK = r"[^[:space:]]"


class Record(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Mode(models.TextChoices):
    SOLO = "SOLO", "Solo"
    TEAM = "TEAM", "Team"


class TenantStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PENDING_REVIEW = "PENDING_REVIEW", "Pending review"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    SUSPENDED = "SUSPENDED", "Suspended"
    ARCHIVED = "ARCHIVED", "Archived"


class MedicalBusinessType(models.TextChoices):
    MEDICAL_PRACTICE = "MEDICAL_PRACTICE", _("Medical practice")
    MEDICAL_CLINIC = "MEDICAL_CLINIC", _("Medical clinic")
    DENTAL_PRACTICE = "DENTAL_PRACTICE", _("Dental practice")
    DENTAL_CLINIC = "DENTAL_CLINIC", _("Dental clinic")
    ALLIED_HEALTH_PRACTICE = "ALLIED_HEALTH_PRACTICE", _("Allied health practice")
    ALLIED_HEALTH_CENTER = "ALLIED_HEALTH_CENTER", _("Allied health center")


class Tenant(Record):
    name = models.CharField(max_length=160, blank=True, default="")
    category = models.ForeignKey(
        "catalog.BusinessCategory", on_delete=PROTECT, null=True, blank=True
    )
    medical_business_type = models.CharField(
        max_length=24, choices=MedicalBusinessType, null=True, blank=True
    )
    description = models.TextField(blank=True, default="", validators=[MaxLengthValidator(4000)])
    contact_phone = models.CharField(max_length=16, blank=True, default="")
    mode = models.CharField(max_length=4, choices=Mode, null=True, blank=True)
    public_email = models.EmailField(blank=True, default="")
    website = models.URLField(max_length=500, blank=True, default="")
    social_links = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=16, choices=TenantStatus, default=TenantStatus.DRAFT)
    registration_completed_at = models.DateTimeField(null=True, blank=True)
    status_changed_at = models.DateTimeField(default=timezone.now)
    moderation_code = models.CharField(max_length=32, blank=True, default="")
    moderation_note = models.CharField(max_length=500, blank=True, default="")
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        permissions = [("moderate_tenant", "Can moderate tenant publication")]
        indexes = [models.Index(fields=["status", "status_changed_at"], name="tenants_review_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(medical_business_type__isnull=True)
                | Q(medical_business_type__in=MedicalBusinessType.values),
                name="tenant_medical_business_type_ck",
            ),
            models.CheckConstraint(
                condition=Q(status__in=TenantStatus.values, revision__gte=1),
                name="tenants_state_revision_ck",
            ),
            models.CheckConstraint(
                condition=Q(mode__isnull=True) | Q(mode__in=Mode.values), name="tenants_mode_ck"
            ),
            models.CheckConstraint(
                condition=Q(contact_phone="") | Q(contact_phone__regex=IRAN_CONTACT_PATTERN),
                name="tenant_contact_iran_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    registration_completed_at__isnull=True,
                    status__in=[TenantStatus.DRAFT, TenantStatus.ARCHIVED],
                )
                | Q(
                    registration_completed_at__isnull=False,
                    name__regex=NONBLANK,
                    category__isnull=False,
                    description__regex=NONBLANK,
                    mode__isnull=False,
                )
                & (
                    Q(contact_phone__regex=IRAN_CONTACT_PATTERN)
                    | Q(pk__in=tuple(DEMO_IDS), contact_phone="")
                ),
                name="tenants_completion_ck",
            ),
        ]

    def __str__(self):
        return self.name or str(self.pk)


class TenantMedicalSpecialty(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT, related_name="medical_specialties")
    profession = models.ForeignKey("catalog.Profession", on_delete=PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "profession"], name="tenant_medical_specialty_once"
            ),
        ]


class BusinessLocation(models.Model):
    tenant = models.OneToOneField(
        Tenant, primary_key=True, on_delete=PROTECT, related_name="location"
    )
    city = models.ForeignKey("locations.City", on_delete=PROTECT)
    region = models.ForeignKey("locations.Region", on_delete=PROTECT, null=True, blank=True)
    fallback_country = models.ForeignKey(
        "locations.Country", on_delete=PROTECT, null=True, blank=True
    )
    administrative_area_text = models.CharField(max_length=160, blank=True, default="")
    address = models.CharField(max_length=500)
    address_detail = models.CharField(max_length=250, blank=True, default="")
    postal_code = models.CharField(max_length=32, blank=True, default="")
    has_building_number = models.BooleanField(null=True)
    building_number = models.CharField(max_length=32, blank=True, default="")
    floor = models.CharField(max_length=32, blank=True, default="")
    unit = models.CharField(max_length=32, blank=True, default="")
    address_confirmed_at = models.DateTimeField(null=True, editable=False)
    operational_timezone = models.CharField(max_length=64, default=IRAN_TIMEZONE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    region__isnull=False, fallback_country__isnull=True, administrative_area_text=""
                )
                | Q(
                    region__isnull=True,
                    fallback_country__isnull=False,
                    administrative_area_text__regex=NONBLANK,
                ),
                name="tenant_location_parent_ck",
            ),
            models.CheckConstraint(
                condition=Q(address__regex=NONBLANK), name="tenant_location_address_ck"
            ),
            models.CheckConstraint(
                condition=Q(address_confirmed_at__isnull=True)
                | (
                    Q(
                        region__isnull=False,
                        fallback_country__isnull=True,
                        postal_code__regex=r"^[0-9]{10}$",
                        has_building_number__isnull=False,
                    )
                    & (
                        Q(has_building_number=True, building_number__regex=NONBLANK)
                        | Q(has_building_number=False, building_number="")
                    )
                ),
                name="tenant_confirmed_address_ck",
            ),
            models.CheckConstraint(
                condition=Q(operational_timezone=IRAN_TIMEZONE),
                name="tenant_timezone_tehran_ck",
            ),
        ]


class Role(models.TextChoices):
    OWNER = "OWNER", "Owner"
    MANAGER = "MANAGER", "Manager"
    EMPLOYEE = "EMPLOYEE", "Employee"


class MemberStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


class Membership(Record):
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT, related_name="memberships")
    user = models.ForeignKey(USER, on_delete=PROTECT, related_name="tenant_memberships")
    role = models.CharField(max_length=8, choices=Role)
    status = models.CharField(max_length=8, choices=MemberStatus, default=MemberStatus.ACTIVE)
    activated_at = models.DateTimeField(default=timezone.now)
    deactivated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "user"], name="tenant_member_once"),
            models.UniqueConstraint(fields=["id", "tenant"], name="membership_id_tenant_key"),
            models.UniqueConstraint(
                fields=["id", "tenant", "user"], name="member_booking_scope_uq"
            ),
            models.UniqueConstraint(
                fields=["tenant"],
                condition=Q(role=Role.OWNER, status=MemberStatus.ACTIVE),
                name="tenant_active_owner_once",
            ),
            models.CheckConstraint(
                condition=Q(role__in=Role.values)
                & (
                    Q(status=MemberStatus.ACTIVE, deactivated_at__isnull=True)
                    | (
                        Q(
                            status=MemberStatus.INACTIVE,
                            deactivated_at__gte=F("activated_at"),
                            deactivated_at__isnull=False,
                        )
                        & ~Q(role=Role.OWNER)
                    )
                ),
                name="tenant_member_state_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "status", "-created_at", "-id"], name="member_workspace_idx"
            ),
            models.Index(fields=["tenant", "-created_at", "-id"], name="tenant_member_list_idx"),
        ]


class StaffProfile(models.Model):
    membership = models.OneToOneField(
        Membership, primary_key=True, on_delete=PROTECT, related_name="staff"
    )
    display_name = models.CharField(max_length=120, blank=True, default="")
    biography = models.TextField(blank=True, default="", validators=[MaxLengthValidator(1000)])
    is_provider_enabled = models.BooleanField(default=False)
    professions = models.ManyToManyField(
        "catalog.Profession", through="StaffProfession", related_name="tenant_staff_profiles"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class StaffProfession(models.Model):
    staff_profile = models.ForeignKey(StaffProfile, on_delete=PROTECT)
    profession = models.ForeignKey("catalog.Profession", on_delete=PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["staff_profile", "profession"], name="tenant_staff_profession_once"
            )
        ]


class InvitationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    ACCEPTED = "ACCEPTED", "Accepted"
    DECLINED = "DECLINED", "Declined"
    EXPIRED = "EXPIRED", "Expired"
    REVOKED = "REVOKED", "Revoked"


class Invitation(Record):
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT, related_name="invitations")
    inviter = models.ForeignKey(Membership, on_delete=PROTECT, related_name="issued_invitations")
    requested_role = models.CharField(max_length=8, choices=Role)
    locale = models.CharField(max_length=2, default="en")
    destination_phone = models.CharField(max_length=16, null=True, editable=False)
    destination_tail = models.CharField(max_length=2, blank=True, default="", editable=False)
    destination_digest = models.CharField(max_length=64, null=True, editable=False)
    issued_phone_revision = models.PositiveBigIntegerField()
    bound_recipient = models.ForeignKey(USER, on_delete=PROTECT, null=True, related_name="+")
    consumed_by = models.ForeignKey(USER, on_delete=PROTECT, null=True, related_name="+")
    accepted_membership = models.ForeignKey(
        Membership, on_delete=PROTECT, null=True, related_name="+"
    )
    status = models.CharField(
        max_length=8, choices=InvitationStatus, default=InvitationStatus.PENDING
    )
    expires_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "destination_digest"],
                condition=Q(status=InvitationStatus.PENDING),
                name="tenant_pending_phone_once",
            ),
            models.CheckConstraint(
                condition=Q(
                    requested_role__in=[Role.MANAGER, Role.EMPLOYEE],
                    locale__in=["en", "fa"],
                    expires_at__gt=F("created_at"),
                ),
                name="tenant_invitation_bounds_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    status=InvitationStatus.PENDING,
                    destination_phone__isnull=False,
                    destination_phone__regex=IRAN_MOBILE_PATTERN,
                    destination_digest__isnull=False,
                    resolved_at__isnull=True,
                )
                | Q(
                    status__in=[
                        InvitationStatus.ACCEPTED,
                        InvitationStatus.DECLINED,
                        InvitationStatus.REVOKED,
                        InvitationStatus.EXPIRED,
                    ],
                    resolved_at__isnull=False,
                    destination_phone__isnull=True,
                ),
                name="tenant_invitation_state_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    status=InvitationStatus.ACCEPTED,
                    accepted_membership__isnull=False,
                    consumed_by__isnull=False,
                )
                | (~Q(status=InvitationStatus.ACCEPTED) & Q(accepted_membership__isnull=True)),
                name="tenant_invitation_consent_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "-created_at", "-id"], name="tenant_invitation_list_idx"
            ),
            models.Index(
                fields=["destination_digest", "-created_at"], name="tenant_invitation_phone_idx"
            ),
            models.Index(
                fields=["expires_at"],
                condition=Q(status=InvitationStatus.PENDING),
                name="tenant_invitation_expiry_idx",
            ),
        ]


class DeliveryStatus(models.TextChoices):
    AWAITING = "AWAITING_CONFIGURATION", "Awaiting delivery prerequisites"
    QUEUED = "QUEUED", "Queued"
    ACCEPTED = "PROVIDER_ACCEPTED", "Provider accepted"
    FAILED = "FAILED", "Failed"
    UNKNOWN = "UNKNOWN_DELIVERY", "Delivery unknown"
    CANCELLED = "CANCELLED", "Cancelled"
    EXPIRED = "EXPIRED", "Expired"


class InvitationDeliveryIntent(Record):
    invitation = models.ForeignKey(Invitation, on_delete=PROTECT, related_name="delivery_intents")
    requested_by = models.ForeignKey(USER, on_delete=PROTECT)
    generation = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=24, choices=DeliveryStatus, default=DeliveryStatus.AWAITING
    )
    delivery_round = models.PositiveIntegerField(default=0)
    notification_id = models.UUIDField(null=True, unique=True)
    next_check_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["invitation", "generation"], name="tenant_delivery_generation_once"
            ),
            models.UniqueConstraint(
                fields=["invitation"],
                condition=Q(status__in=[DeliveryStatus.AWAITING, DeliveryStatus.QUEUED]),
                name="tenant_delivery_live_once",
            ),
            models.CheckConstraint(
                condition=Q(generation__gte=1, status__in=DeliveryStatus.values),
                name="tenant_delivery_generation_ck",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_check_at", "id"],
                condition=Q(status__in=[DeliveryStatus.AWAITING, DeliveryStatus.QUEUED]),
                name="tenant_delivery_due_idx",
            ),
            models.Index(fields=["requested_by", "-created_at"], name="tenant_delivery_actor_idx"),
        ]


class MediaState(models.TextChoices):
    RESERVED = "RESERVED", "Reserved"
    STORED = "STORED", "Stored"
    ATTACHED = "ATTACHED", "Attached"
    DELETE_PENDING = "DELETE_PENDING", "Delete pending"


class TenantMediaObject(Record):
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT)
    storage_key = models.CharField(max_length=180, unique=True)
    state = models.CharField(max_length=16, choices=MediaState, default=MediaState.RESERVED)
    byte_size = models.PositiveIntegerField(null=True)
    width = models.PositiveSmallIntegerField(null=True)
    height = models.PositiveSmallIntegerField(null=True)
    next_cleanup_at = models.DateTimeField(null=True)
    cleanup_attempts = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [
            models.Index(
                fields=["next_cleanup_at"],
                condition=~Q(state=MediaState.ATTACHED),
                name="tenant_media_cleanup_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(fields=["id", "tenant"], name="tenant_media_scope_uq"),
            models.CheckConstraint(
                condition=Q(state__in=MediaState.values), name="tenant_media_state_ck"
            ),
        ]


class BusinessImage(Record):
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT, related_name="images")
    media_object = models.OneToOneField(TenantMediaObject, on_delete=PROTECT, related_name="image")
    position = models.PositiveSmallIntegerField()
    is_cover = models.BooleanField(default=False)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.CheckConstraint(condition=Q(position__lte=5), name="tenant_image_position_ck"),
            models.UniqueConstraint(
                fields=["tenant", "position"],
                deferrable=models.Deferrable.DEFERRED,
                name="tenant_image_position_once",
            ),
            models.UniqueConstraint(
                fields=["tenant"], condition=Q(is_cover=True), name="tenant_image_cover_once"
            ),
        ]


class TenantCommandReceipt(models.Model):
    actor = models.ForeignKey(USER, on_delete=PROTECT)
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT, null=True)
    scope = models.CharField(max_length=24)
    key = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    state = models.CharField(max_length=12, default="IN_PROGRESS")
    result_ids = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["actor", "scope", "key"], name="tenant_command_once"),
            models.CheckConstraint(
                condition=Q(state__in=["IN_PROGRESS", "COMPLETED"], expires_at__gt=F("created_at")),
                name="tenant_command_state_ck",
            ),
        ]


class TenantAuditEvent(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=PROTECT, related_name="audit_events")
    actor = models.ForeignKey(USER, on_delete=PROTECT, null=True)
    event_type = models.CharField(max_length=48)
    target_id = models.UUIDField(null=True)
    correlation_id = models.UUIDField(default=uuid4)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["tenant", "-created_at", "-id"], name="tenant_audit_list_idx")
        ]


class TenantLegalDetails(models.Model):
    class Type(models.TextChoices):
        NATURAL_PERSON = "NATURAL_PERSON"
        LEGAL_ENTITY = "LEGAL_ENTITY"

    tenant = models.OneToOneField(
        Tenant, primary_key=True, on_delete=PROTECT, related_name="legal_details"
    )
    legal_type = models.CharField(max_length=14, choices=Type)
    license_number = models.CharField(max_length=80, blank=True, default="")
    legal_entity_id = models.CharField(max_length=11, blank=True, default="")

    class Meta:
        default_permissions = ("view",)
        constraints = [
            models.CheckConstraint(
                condition=Q(legal_type="NATURAL_PERSON", legal_entity_id="")
                | Q(legal_type="LEGAL_ENTITY", legal_entity_id__regex=r"^[0-9]{11}$"),
                name="tenant_legal_details_type_ck",
            )
        ]


class PayoutStatus(models.TextChoices):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"


class TenantPayoutAccount(models.Model):
    tenant = models.OneToOneField(Tenant, primary_key=True, on_delete=PROTECT)
    membership = models.ForeignKey(Membership, on_delete=PROTECT)
    owner = models.ForeignKey(USER, on_delete=PROTECT, related_name="+")
    identity_revision = models.PositiveBigIntegerField()
    revision = models.PositiveBigIntegerField()
    submission_revision = models.PositiveBigIntegerField()
    status = models.CharField(max_length=8, choices=PayoutStatus)
    key_id = models.CharField(max_length=32)
    envelope_version = models.PositiveSmallIntegerField(default=1)
    nonce = models.BinaryField(max_length=12)
    ciphertext = models.BinaryField(max_length=42)
    created_at = models.DateTimeField()
    submitted_at = models.DateTimeField()
    reviewer = models.ForeignKey(USER, null=True, on_delete=PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True)
    decision_reason = models.CharField(max_length=24, blank=True, default="")

    class Meta:
        default_permissions = ()
        permissions = [("review_payout_account", "Can review tenant payout accounts")]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    reviewer__isnull=True,
                    reviewed_at__isnull=True,
                    decision_reason="",
                    status=PayoutStatus.PENDING,
                )
                | Q(
                    reviewer__isnull=False,
                    reviewed_at__isnull=False,
                    reviewed_at__gte=F("submitted_at"),
                    decision_reason="",
                    status=PayoutStatus.VERIFIED,
                )
                | Q(
                    reviewer__isnull=False,
                    reviewed_at__isnull=False,
                    reviewed_at__gte=F("submitted_at"),
                    decision_reason__in=("insufficient_evidence", "account_mismatch", "resubmit"),
                    status=PayoutStatus.REJECTED,
                ),
                name="tenant_payout_decision_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    envelope_version=1,
                    identity_revision__gt=0,
                    submission_revision__gt=0,
                    revision__gte=F("submission_revision"),
                    submitted_at__gte=F("created_at"),
                ),
                name="tenant_payout_revision_ck",
            ),
        ]


class TenantPayoutReviewAudit(models.Model):
    account = models.ForeignKey(TenantPayoutAccount, on_delete=PROTECT)
    reviewer = models.ForeignKey(USER, on_delete=PROTECT)
    submission_revision = models.PositiveBigIntegerField()
    recorded_at = models.DateTimeField()
    decision = models.CharField(
        max_length=8, choices=[("VERIFIED", "Verified"), ("REJECTED", "Rejected")]
    )
    reason = models.CharField(max_length=24, blank=True, default="")

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["account", "submission_revision"], name="tenant_payout_review_once_uq"
            ),
            models.CheckConstraint(
                condition=Q(submission_revision__gt=0)
                & (
                    Q(decision="VERIFIED", reason="")
                    | Q(
                        decision="REJECTED",
                        reason__in=("insufficient_evidence", "account_mismatch", "resubmit"),
                    )
                ),
                name="tenant_payout_review_shape_ck",
            ),
        ]
