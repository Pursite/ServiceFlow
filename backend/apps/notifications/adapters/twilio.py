import json
from base64 import b64encode
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode

from phonenumbers import NumberParseException, parse, region_code_for_number

from ..contracts import DeliveryOutcome, SMSMessage
from ..provider_settings import SMSSettings


def supports_destination(config: SMSSettings, destination=None, *, region=None):
    if destination is None:
        return region is None or region in config.twilio_allowed_regions
    try:
        country = region_code_for_number(parse(destination, None))
    except NumberParseException:
        return False
    return (
        country != "IR"
        and country in config.twilio_allowed_regions
        and (region is None or country == region)
    )


class TwilioSMSProvider:
    supports_idempotency = False
    idempotency_window = None

    def __init__(self, config: SMSSettings):
        self.config = config

    def send(self, message: SMSMessage) -> DeliveryOutcome:
        config = self.config
        if not message.text or not supports_destination(config, message.destination):
            return DeliveryOutcome.PERMANENT_REJECTION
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
