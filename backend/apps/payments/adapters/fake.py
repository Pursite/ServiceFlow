"""Synthetic transport with no provider I/O."""

from datetime import timedelta

from ..contracts import Capabilities, Gateway, Outcome, Session, Verification

CAPABILITIES = Capabilities(
    "TOMAN", 1, 500_000_000, timedelta(minutes=10), inquiry=True, correlation_lookup=True
)


class FakeGateway(Gateway):
    def __init__(self, scenario="success"):
        self.scenario = scenario

    def initiate(self, request):
        states = {"initiation_timeout": Outcome.UNKNOWN, "rejected": Outcome.FAILED}
        if self.scenario in states:
            return Session(states[self.scenario])
        return Session(Outcome.ACCEPTED, f"fake-{request.order}")

    def verify(self, authority, amount):
        if self.scenario in {"pending", "verification_timeout", "ambiguous", "incomplete_101"}:
            return Verification(Outcome.UNKNOWN)
        if self.scenario in {"wrong_amount", "wrong_merchant", "wrong_reference"}:
            return Verification(Outcome.MISMATCH)
        if self.scenario == "cancelled":
            return Verification(Outcome.FAILED)
        return Verification(Outcome.VERIFIED, f"verified-{authority}")

    def inquire(self, authority):
        return self.verify(authority, 0).outcome
