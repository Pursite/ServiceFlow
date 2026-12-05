from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models.functions import Length
from django.utils.translation import gettext_lazy as _

from .policy import MAX_DESCRIPTION, MAX_IMAGE_BYTES, MIN_DESCRIPTION


class Category(models.TextChoices):
    TECHNICAL = "TECHNICAL", _("Technical issues")
    PAYMENT = "PAYMENT", _("Payment issues")
    TENANT = "TENANT", _("Business-related issues")
    OTHER = "OTHER", _("Others")


class Status(models.TextChoices):
    OPEN = "OPEN", _("Open")
    IN_REVIEW = "IN_REVIEW", _("In review")
    CLOSED = "CLOSED", _("Closed")


class Ticket(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    category = models.CharField(max_length=9, choices=Category)
    description = models.TextField()
    status = models.CharField(max_length=9, choices=Status, default=Status.OPEN)
    revision = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    last_message_at = models.DateTimeField(null=True)
    last_support_reply_at = models.DateTimeField(null=True)
    auto_close_at = models.DateTimeField(null=True)
    timeout_hours = models.PositiveSmallIntegerField(null=True)
    submission_key = models.UUIDField()
    fingerprint = models.CharField(max_length=64, editable=False)
    fingerprint_key_id = models.CharField(max_length=32, editable=False)
    fingerprint_version = models.PositiveSmallIntegerField(default=1, editable=False)
    has_attachment = models.BooleanField(default=False)
    assigned_grant = models.ForeignKey(
        "accounts.PlatformSupportGrant", null=True, on_delete=models.PROTECT, related_name="tickets"
    )
    assigned_grant_revision = models.PositiveBigIntegerField(null=True)
    assignment_revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        default_permissions = ("view",)
        permissions = [
            ("view_ticket_attachment", "Can view support ticket attachments"),
            ("review_ticket", "Can start support ticket review"),
            ("close_ticket", "Can close support tickets"),
        ]
        indexes = [
            models.Index(
                fields=["assigned_grant", "assigned_grant_revision", "-created_at", "-id"],
                name="tickets_assignment_scope_idx",
            ),
            models.Index(
                fields=["created_at", "id"],
                condition=models.Q(assigned_grant__isnull=True) & ~models.Q(status=Status.CLOSED),
                name="tickets_unassigned_queue_idx",
            ),
            models.Index(
                fields=["submitted_by", "-created_at", "-id"], name="tickets_owner_page_idx"
            ),
            models.Index(fields=["status", "created_at", "id"], name="tickets_review_queue_idx"),
            models.Index(
                fields=["auto_close_at", "id"],
                condition=models.Q(status=Status.IN_REVIEW),
                name="tickets_closure_due_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(assigned_grant__isnull=True, assigned_grant_revision__isnull=True)
                    | (
                        models.Q(
                            assigned_grant__isnull=False,
                            assigned_grant_revision__isnull=False,
                            assigned_grant_revision__gte=1,
                            assignment_revision__gte=1,
                        )
                        & ~models.Q(assigned_grant=models.F("submitted_by"))
                    )
                ),
                name="tickets_assignment_shape_ck",
            ),
            models.UniqueConstraint(
                fields=["submitted_by", "submission_key"], name="tickets_replay_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(category__in=Category.values), name="tickets_category_ck"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    models.lookups.GreaterThanOrEqual(Length("description"), MIN_DESCRIPTION),
                    models.lookups.LessThanOrEqual(Length("description"), MAX_DESCRIPTION),
                ),
                name="tickets_description_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(status=Status.OPEN, revision=1)
                | models.Q(status=Status.IN_REVIEW, revision=2)
                | models.Q(status=Status.CLOSED, revision__in=(2, 3)),
                name="tickets_lifecycle_revision_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    last_support_reply_at__isnull=True,
                    auto_close_at__isnull=True,
                    timeout_hours__isnull=True,
                )
                | (
                    models.Q(
                        last_support_reply_at__isnull=False,
                        auto_close_at__isnull=False,
                        last_message_at__gte=models.F("last_support_reply_at"),
                        last_message_at__isnull=False,
                        timeout_hours__isnull=False,
                        timeout_hours__range=(3, 24),
                    )
                    & ~models.Q(status=Status.OPEN)
                ),
                name="tickets_deadline_shape_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(last_message_at__isnull=True)
                | models.Q(last_message_at__gte=models.F("created_at")),
                name="tickets_last_message_time_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(updated_at__gte=models.F("created_at")),
                name="tickets_time_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    fingerprint_version=1,
                    fingerprint__regex=r"^[a-f0-9]{64}$",
                    fingerprint_key_id__regex=r"^[a-zA-Z0-9_-]{1,32}$",
                ),
                name="tickets_fingerprint_ck",
            ),
        ]


class TicketAttachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    uploader = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    ticket = models.OneToOneField(
        Ticket, on_delete=models.PROTECT, null=True, related_name="attachment"
    )
    content_type = models.CharField(max_length=10, default="image/webp")
    byte_size = models.PositiveIntegerField()
    width = models.PositiveSmallIntegerField()
    height = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField()
    stored_at = models.DateTimeField(null=True)
    reclaim_at = models.DateTimeField(null=True)
    cleanup_attempts = models.PositiveSmallIntegerField(default=0)

    @property
    def storage_key(self):
        return f"{self.pk.hex}.webp"

    class Meta:
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["reclaim_at", "id"],
                condition=models.Q(ticket__isnull=True),
                name="tickets_media_cleanup_idx",
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    content_type="image/webp",
                    byte_size__range=(1, MAX_IMAGE_BYTES),
                    width__range=(1, 2048),
                    height__range=(1, 2048),
                ),
                name="tickets_media_format_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(ticket__isnull=True, reclaim_at__isnull=False)
                | models.Q(ticket__isnull=False, stored_at__isnull=False, reclaim_at__isnull=True),
                name="tickets_media_state_ck",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(stored_at__isnull=True)
                    | models.Q(stored_at__gte=models.F("created_at"))
                )
                & (
                    models.Q(reclaim_at__isnull=True)
                    | models.Q(reclaim_at__gte=models.F("created_at"))
                ),
                name="tickets_media_time_ck",
            ),
        ]


class TicketEvent(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    origin = models.CharField(max_length=6, default="HUMAN")
    revision = models.PositiveSmallIntegerField()
    previous_status = models.CharField(max_length=9, choices=Status, blank=True)
    status = models.CharField(max_length=9, choices=Status)
    occurred_at = models.DateTimeField()
    correlation_id = models.UUIDField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["ticket", "revision"], name="tickets_event_revision_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(revision=1, previous_status="", status=Status.OPEN)
                | models.Q(revision=2, previous_status=Status.OPEN, status=Status.IN_REVIEW)
                | models.Q(revision=2, previous_status=Status.OPEN, status=Status.CLOSED)
                | models.Q(revision=3, previous_status=Status.IN_REVIEW, status=Status.CLOSED),
                name="tickets_event_lifecycle_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(origin="HUMAN", actor__isnull=False)
                | models.Q(origin="SYSTEM", actor__isnull=True, revision=3, status=Status.CLOSED),
                name="tickets_event_origin_ck",
            ),
        ]


class AuthorRole(models.TextChoices):
    CUSTOMER = "CUSTOMER", _("Customer")
    SUPPORT = "SUPPORT", _("Support")


class TicketMessage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    author_role = models.CharField(max_length=8, choices=AuthorRole)
    body = models.TextField()
    created_at = models.DateTimeField()
    request_key = models.UUIDField()
    fingerprint = models.CharField(max_length=64, editable=False)
    fingerprint_key_id = models.CharField(max_length=32, editable=False)
    fingerprint_version = models.PositiveSmallIntegerField(default=1, editable=False)
    correlation_id = models.UUIDField()

    class Meta:
        default_permissions = ()
        indexes = [
            models.Index(fields=["ticket", "-created_at", "-id"], name="tickets_messages_page_idx"),
            models.Index(
                fields=["author", "created_at", "id"],
                condition=models.Q(author_role="SUPPORT"),
                name="tickets_support_replies_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["ticket", "author", "request_key"], name="tickets_message_replay_uq"
            ),
            models.CheckConstraint(
                condition=models.Q(author_role__in=AuthorRole.values),
                name="tickets_message_role_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    models.lookups.GreaterThanOrEqual(Length("body"), 1),
                    models.lookups.LessThanOrEqual(Length("body"), MAX_DESCRIPTION),
                ),
                name="tickets_message_body_ck",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    fingerprint_version=1,
                    fingerprint__regex=r"^[a-f0-9]{64}$",
                    fingerprint_key_id__regex=r"^[a-zA-Z0-9_-]{1,32}$",
                ),
                name="tickets_message_fingerprint_ck",
            ),
        ]


class TicketAssignmentEvent(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="assignment_events")
    revision = models.PositiveBigIntegerField()
    previous_grant = models.ForeignKey(
        "accounts.PlatformSupportGrant", null=True, on_delete=models.PROTECT, related_name="+"
    )
    previous_grant_revision = models.PositiveBigIntegerField(null=True)
    next_grant = models.ForeignKey(
        "accounts.PlatformSupportGrant", null=True, on_delete=models.PROTECT, related_name="+"
    )
    next_grant_revision = models.PositiveBigIntegerField(null=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    request_key = models.UUIDField(null=True)
    occurred_at = models.DateTimeField()
    correlation_id = models.UUIDField()

    class Meta:
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["next_grant", "-occurred_at", "-id"], name="tickets_assignment_fair_idx"
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["ticket", "revision"], name="tickets_assignment_event_uq"
            ),
            models.UniqueConstraint(
                fields=["ticket", "actor", "request_key"], name="tickets_assignment_replay_uq"
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1)
                & (
                    models.Q(actor__isnull=True, request_key__isnull=True)
                    | models.Q(
                        actor__isnull=False, request_key__isnull=False, next_grant__isnull=False
                    )
                ),
                name="tickets_assignment_event_origin_ck",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(previous_grant__isnull=True, previous_grant_revision__isnull=True)
                    | models.Q(
                        previous_grant__isnull=False,
                        previous_grant_revision__isnull=False,
                        previous_grant_revision__gte=1,
                    )
                )
                & (
                    models.Q(next_grant__isnull=True, next_grant_revision__isnull=True)
                    | models.Q(
                        next_grant__isnull=False,
                        next_grant_revision__isnull=False,
                        next_grant_revision__gte=1,
                    )
                ),
                name="tickets_assignment_event_shape_ck",
            ),
        ]


class TicketReadState(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="read_states")
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    audience = models.CharField(max_length=8, choices=AuthorRole)
    assignment_revision = models.PositiveBigIntegerField(default=0)
    lifecycle_revision = models.PositiveSmallIntegerField(default=0)
    message_count = models.PositiveBigIntegerField(default=0)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["ticket", "account", "audience"], name="tickets_read_state_uq"
            ),
            models.CheckConstraint(
                condition=models.Q(audience=AuthorRole.CUSTOMER, assignment_revision=0)
                | models.Q(audience=AuthorRole.SUPPORT, assignment_revision__gte=1),
                name="tickets_read_state_scope_ck",
            ),
        ]
