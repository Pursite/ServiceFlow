"""Provider-neutral gateway I/O. Only authenticated verification can yield principal."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class Outcome(StrEnum):
    ACCEPTED = "ACCEPTED"
    PENDING = "PENDING"
    FAILED = "FAILED"
    VERIFIED = "VERIFIED"
    MISMATCH = "MISMATCH"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Capabilities:
    unit: str
    minimum: int
    maximum: int
    payment_window: timedelta | None = None
    repeat_initiation: bool = False
    inquiry: bool = False
    correlation_lookup: bool = False

    def encode(self, tomans: int) -> int:
        if type(tomans) is not int:
            raise ValueError("Invalid payment principal")
        amount = tomans * (10 if self.unit == "IRR" else 1)
        if not self.minimum <= amount <= self.maximum:
            raise ValueError("Unsupported payment principal")
        return amount


@dataclass(frozen=True)
class Start:
    amount: int
    unit: str
    callback_url: str
    order: str


@dataclass(frozen=True)
class Session:
    outcome: Outcome
    authority: str = ""
    expires_at: datetime | None = None


@dataclass(frozen=True)
class Verification:
    outcome: Outcome
    reference: str = ""
    fee: int | None = None


class Gateway:
    def initiate(self, request: Start) -> Session:
        raise NotImplementedError

    def verify(self, authority: str, amount: int) -> Verification:
        raise NotImplementedError

    def inquire(self, authority: str) -> Outcome:
        return Outcome.UNKNOWN

    def recover(self, callback_url: str, amount: int) -> str:
        return ""
