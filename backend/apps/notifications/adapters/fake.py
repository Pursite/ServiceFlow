from ..contracts import DeliveryOutcome, SMSMessage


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
