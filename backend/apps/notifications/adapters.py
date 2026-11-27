import json
from base64 import b64encode
from contextlib import suppress
from http.client import HTTPException, HTTPSConnection
from smtplib import SMTPAuthenticationError, SMTPConnectError, SMTPDataError, SMTPNotSupportedError
from ssl import SSLCertVerificationError
from urllib.parse import urlencode

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from phonenumbers import NumberParseException, parse, region_code_for_number

from .contracts import DeliveryOutcome, EmailMessage, SMSMessage
from .provider_settings import FILE_EMAIL_BACKEND, LOCMEM_EMAIL_BACKEND, SMTP_EMAIL_BACKEND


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


def _twilio_supports(destination):
    try:
        country = region_code_for_number(parse(destination, None))
    except NumberParseException:
        return False
    return country != "IR" and country in settings.SMS.twilio_allowed_regions


class TwilioSMSProvider:
    supports_idempotency = False
    idempotency_window = None

    def send(self, message: SMSMessage) -> DeliveryOutcome:
        if not message.text or not _twilio_supports(message.destination):
            return DeliveryOutcome.PERMANENT_REJECTION
        config = settings.SMS
        credentials = b64encode(f"{config.api_key}:{config.api_secret}".encode("ascii")).decode(
            "ascii"
        )
        connection = HTTPSConnection("api.twilio.com", timeout=config.timeout)
        try:
            connection.request(
                "POST",
                f"/2010-04-01/Accounts/{config.twilio_account_sid}/Messages.json",
                urlencode(
                    {"To": message.destination, "From": config.sender_id, "Body": message.text}
                ),
                {
                    "Authorization": f"Basic {credentials}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            response = connection.getresponse()
            if response.status == 429:
                return DeliveryOutcome.RETRYABLE_REJECTION
            if 400 <= response.status < 500 and response.status not in (408, 409):
                return DeliveryOutcome.PERMANENT_REJECTION
            if response.status != 201:
                return DeliveryOutcome.UNKNOWN
            body = response.read(16_385)
            if len(body) > 16_384:
                return DeliveryOutcome.UNKNOWN
            result = json.loads(body)
            if (
                isinstance(result, dict)
                and isinstance(result.get("sid"), str)
                and result["sid"].startswith("SM")
                and result.get("status") in ("accepted", "queued", "sending", "sent", "delivered")
            ):
                return DeliveryOutcome.ACCEPTED
        except OSError, HTTPException, ValueError:
            # A lost or malformed response does not prove rejection.
            pass
        finally:
            connection.close()
        return DeliveryOutcome.UNKNOWN


def delivery_route(channel, *, recipient=None):
    if channel == "sms" and settings.SMS_ENABLED:
        if (
            settings.PRODUCTION
            and settings.SMS_PROVIDER == "twilio"
            and (recipient is None or _twilio_supports(recipient))
        ):
            return "twilio-sms"
        if not settings.PRODUCTION and settings.SMS_PROVIDER == "fake":
            return "fake-sms"
    if channel == "email" and settings.EMAIL_ENABLED:
        if settings.PRODUCTION and settings.EMAIL_BACKEND == SMTP_EMAIL_BACKEND:
            return "smtp-email"
        if not settings.PRODUCTION:
            if settings.EMAIL_BACKEND == FILE_EMAIL_BACKEND and not settings.TESTING:
                return "file-email"
            if settings.EMAIL_BACKEND == LOCMEM_EMAIL_BACKEND and settings.TESTING:
                return "test-email"
    raise ProviderUnavailable()


def provider_for_route(route):
    providers = {
        "fake-sms": ("sms", FakeSMSProvider),
        "twilio-sms": ("sms", TwilioSMSProvider),
        "file-email": ("email", DjangoEmailProvider),
        "test-email": ("email", DjangoEmailProvider),
        "smtp-email": ("email", DjangoEmailProvider),
    }
    channel, provider = providers.get(route, (None, None))
    if channel is None or delivery_route(channel) != route:
        raise ProviderUnavailable()
    return provider()
