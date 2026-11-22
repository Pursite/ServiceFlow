from contextlib import suppress
from smtplib import SMTPAuthenticationError, SMTPConnectError, SMTPDataError, SMTPNotSupportedError
from ssl import SSLCertVerificationError

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from .contracts import DeliveryOutcome, EmailMessage, SMSMessage


class FakeSMSProvider:
    """In-process synthetic delivery sink. It never contacts a network."""

    supports_idempotency = False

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
