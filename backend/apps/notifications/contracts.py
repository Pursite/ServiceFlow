from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class ProviderUnavailable(Exception):
    def __init__(self):
        super().__init__("The pinned delivery route is unavailable.")


class DeliveryKeyUnavailable(Exception):
    def __init__(self):
        super().__init__("A required notification key is unavailable.")


class SMSTemplate(StrEnum):
    PHONE_LOGIN = "phone_login"
    VERIFY_PHONE = "verify_phone"
    CHANGE_PHONE = "change_phone"
    SET_PASSWORD = "set_password"
    REAUTH_PHONE = "reauth_phone"
    PASSWORD_RESET = "password_reset"


class EmailTemplate(StrEnum):
    CONFIRM_EMAIL = "confirm_email"
    RECLAIM_EMAIL = "reclaim_email"
    CHANGE_EMAIL = "change_email"
    VERIFY_EMAIL_OWNER = "verify_email_owner"
    SUPPORT_ELEVATION = "support_elevation"
    SECURITY_NOTICE = "security_notice"
    PASSWORD_RESET = "password_reset"


class DeliveryOutcome(StrEnum):
    ACCEPTED = "accepted"
    RETRYABLE_REJECTION = "retryable_rejection"
    PERMANENT_REJECTION = "permanent_rejection"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ApprovedSMSTemplate:
    provider_template_id: str
    variables: tuple[tuple[str, str], ...] = field(repr=False)


@dataclass(frozen=True)
class SMSMessage:
    delivery_id: UUID
    destination: str = field(repr=False)
    template: str
    locale: str
    text: str | None = field(default=None, repr=False)
    approved_template: ApprovedSMSTemplate | None = field(default=None, repr=False)

    def __post_init__(self):
        if (self.text is None) == (self.approved_template is None):
            raise ValueError("SMS requires exactly one delivery format.")


@dataclass(frozen=True)
class EmailMessage:
    delivery_id: UUID
    destination: str = field(repr=False)
    template: str
    locale: str
    subject: str = field(repr=False)
    text: str = field(repr=False)
    html: str = field(repr=False)


class SMSProvider(Protocol):
    supports_idempotency: bool
    idempotency_window: timedelta | None

    def send(self, message: SMSMessage) -> DeliveryOutcome:
        """Send once. If supported, use delivery_id as the stable idempotency key."""
        ...


class EmailProvider(Protocol):
    supports_idempotency: bool
    idempotency_window: timedelta | None

    def send(self, message: EmailMessage) -> DeliveryOutcome:
        """Send once and classify provider acceptance without exposing provider errors."""
        ...


@dataclass(frozen=True)
class OtpMessageContext:
    code: str = field(repr=False)
    expiration_minutes: int
    app_name: str = "ServiceFlow"


@dataclass(frozen=True)
class NoticeMessageContext:
    app_name: str = "ServiceFlow"


class GuardDecision(StrEnum):
    SEND = "send"
    DEFER = "defer"
    CANCEL = "cancel"
    AWAITING_APPROVAL = "awaiting_approval"


@dataclass(frozen=True)
class DeliveryGuardRequest:
    delivery_id: UUID
    guard_ref: UUID
    channel: str
    expires_at: datetime
    recipient: str = field(repr=False)


INVITATION_TEMPLATES = frozenset({"business_invitation_sign_in", "business_invitation_register"})


@dataclass(frozen=True)
class InvitationMessageContext:
    landing_url: str = field(repr=False)
    app_name: str = "ServiceFlow"


BOOKING_TEMPLATE = "booking_activity"


@dataclass(frozen=True)
class BookingMessageContext:
    appointments_url: str = field(repr=False)
    app_name: str = "ServiceFlow"


FINANCIAL_TEMPLATE = "wallet_activity"
PAYMENT_TEMPLATE = "payment_activity"


class FinancialNoticePurpose(StrEnum):
    TOP_UP = "TOP_UP"
    BOOKING_RETURN = "BOOKING_RETURN"
    REFUND = "REFUND"
    CUSTOMER_ASSESSMENT = "CUSTOMER_ASSESSMENT"
    OWNER_ASSESSMENT = "OWNER_ASSESSMENT"
    OWNER_NEGATIVE = "OWNER_NEGATIVE"
    REMINDER = "REMINDER"
    OVERDUE = "OVERDUE"
    CREDITED = "CREDITED"
    REOPENED = "REOPENED"


@dataclass(frozen=True)
class FinancialNoticeContext:
    purpose: FinancialNoticePurpose
    wallet_url: str = field(repr=False)
    app_name: str = "ServiceFlow"
