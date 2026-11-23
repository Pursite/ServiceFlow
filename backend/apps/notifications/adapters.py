from contextlib import suppress
from smtplib import SMTPAuthenticationError, SMTPConnectError, SMTPDataError, SMTPNotSupportedError
from ssl import SSLCertVerificationError

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from .contracts import DeliveryOutcome, EmailMessage, SMSMessage


class FakeSMSProvider:
    """In-process synthetic delivery sink. It never contacts a network."""

    supports_idempotency = False
    idempotency_window = None

    def __init__(self, outcome=DeliveryOutcome.ACCEPTED):
        self.outcome = outcome
        self.messages: list[SMSMessage] = []

    def send(self, message: SMSMessage) -> DeliveryOutcome:
        if self.outcome == DeliveryOutcome.ACCEPTED:
            self.messages.append(message)
        return self.outcome


def _rejected_status(status):
    if 400 <= status < 500:
        return DeliveryOutcome.RETRYABLE_REJECTION
    if 500 <= status < 600:
        return DeliveryOutcome.PERMANENT_REJECTION
    return DeliveryOutcome.UNKNOWN


class DjangoEmailProvider:
    supports_idempotency = False
    idempotency_window = None

    def send(self, message: EmailMessage) -> DeliveryOutcome:
        if not settings.EMAIL_ENABLED:
            return DeliveryOutcome.PERMANENT_REJECTION

        connection = get_connection(fail_silently=False)
        email = EmailMultiAlternatives(
            subject=message.subject,
            body=message.text,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[message.destination],
            connection=connection,
        )
        email.attach_alternative(message.html, "text/html")
        try:
            try:
                connection.open()
            except (
                SMTPAuthenticationError,
                SMTPNotSupportedError,
                SSLCertVerificationError,
            ):
                return DeliveryOutcome.PERMANENT_REJECTION
            except SMTPConnectError as error:
                return _rejected_status(error.smtp_code)
            except OSError:
                # Opening precedes message submission. Acceptance is impossible here.
                return DeliveryOutcome.RETRYABLE_REJECTION
            try:
                accepted = email.send(fail_silently=False)
            except SMTPDataError as error:
                return _rejected_status(error.smtp_code)
            except OSError:
                # A disconnect during submission can follow provider acceptance.
                return DeliveryOutcome.UNKNOWN
            return DeliveryOutcome.ACCEPTED if accepted == 1 else DeliveryOutcome.UNKNOWN
        finally:
            with suppress(OSError):
                connection.close()


class ProviderUnavailable(Exception):
    def __init__(self):
        super().__init__("The pinned delivery route is unavailable.")


def local_route(channel):
    from .provider_settings import FILE_EMAIL_BACKEND, LOCMEM_EMAIL_BACKEND

    if settings.PRODUCTION:
        raise ProviderUnavailable()
    if channel == "sms" and settings.SMS_ENABLED and settings.SMS_PROVIDER == "fake":
        return "fake-sms"
    if channel == "email" and settings.EMAIL_ENABLED:
        match settings.EMAIL_BACKEND:
            case backend if backend == FILE_EMAIL_BACKEND and not settings.TESTING:
                return "file-email"
            case backend if backend == LOCMEM_EMAIL_BACKEND and settings.TESTING:
                return "test-email"
    raise ProviderUnavailable()


def resolve_local_provider(route):
    channel = "sms" if route == "fake-sms" else "email"
    if local_route(channel) != route:
        raise ProviderUnavailable()
    return FakeSMSProvider() if channel == "sms" else DjangoEmailProvider()
