from contextlib import suppress
from smtplib import SMTPAuthenticationError, SMTPConnectError, SMTPDataError, SMTPNotSupportedError
from ssl import SSLCertVerificationError

from django.core.mail import EmailMultiAlternatives, get_connection

from ..contracts import DeliveryOutcome, EmailMessage
from ..provider_settings import (
    EMAIL_BACKENDS,
    FILE_EMAIL_BACKEND,
    SMTP_EMAIL_BACKEND,
    EmailSettings,
)


def _rejected_status(status):
    if 400 <= status < 500:
        return DeliveryOutcome.RETRYABLE_REJECTION
    if 500 <= status < 600:
        return DeliveryOutcome.PERMANENT_REJECTION
    return DeliveryOutcome.UNKNOWN


class DjangoEmailProvider:
    supports_idempotency = False
    idempotency_window = None

    def __init__(self, config: EmailSettings):
        self.config = config

    def send(self, message: EmailMessage) -> DeliveryOutcome:
        config = self.config
        if not config.enabled or config.backend not in EMAIL_BACKENDS.values():
            return DeliveryOutcome.PERMANENT_REJECTION

        kwargs = {}
        if config.backend == SMTP_EMAIL_BACKEND:
            kwargs = {
                "host": config.host,
                "port": config.port,
                "username": config.username,
                "password": config.password,
                "use_tls": config.use_tls,
                "use_ssl": config.use_ssl,
                "timeout": config.timeout,
            }
        elif config.backend == FILE_EMAIL_BACKEND:
            kwargs["file_path"] = config.file_path
        connection = get_connection(backend=config.backend, fail_silently=False, **kwargs)
        email = EmailMultiAlternatives(
            subject=message.subject,
            body=message.text,
            from_email=config.from_address,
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
