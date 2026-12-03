"""ZarinPal REST v4 contract reviewed 2026-12-03."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..contracts import Capabilities, Gateway, Outcome, Session, Verification

ORIGIN = "https://payment.zarinpal.com"
SANDBOX_ORIGIN = "https://sandbox.zarinpal.com"
CAPABILITIES = Capabilities("IRR", 10, 1_000_000_000, inquiry=True, correlation_lookup=True)
MAX_BODY = 65_536
AUTHORITY = re.compile(r"[AS][0-9A-Za-z]{35}\Z")
LIMITS = frozenset({-9, -10, -11, -13, -14, -15, -16, -17, -18, -19, -40, -41})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def transport(url, data, timeout):
    request = Request(
        url,
        json.dumps(data).encode(),
        {"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        try:
            response = build_opener(NoRedirect()).open(request, timeout=timeout)
        except HTTPError as error:
            response = error
        with response:
            if not (200 <= response.status < 300 or response.status in (400, 422)):
                return {}
            raw = response.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return {}
        result = json.loads(raw)
        return result if isinstance(result, dict) else {}
    except URLError, OSError, ValueError, RecursionError:
        return {}


class ZarinPalV4Gateway(Gateway):
    def __init__(self, merchant, *, sandbox=False, timeout=10, send=transport):
        self._merchant = merchant
        self._origin = SANDBOX_ORIGIN if sandbox else ORIGIN
        self._timeout = timeout
        self._send = send
        self._prefix = "S" if sandbox else "A"

    def _call(self, operation, **data):
        result = self._send(
            f"{self._origin}/pg/v4/payment/{operation}.json",
            {"merchant_id": self._merchant, **data},
            self._timeout,
        )
        value = result.get("data")
        if isinstance(value, dict):
            return value
        errors = result.get("errors")
        return errors if isinstance(errors, dict) else {}

    def _valid(self, authority):
        return (
            isinstance(authority, str)
            and authority.startswith(self._prefix)
            and AUTHORITY.fullmatch(authority)
        )

    def initiate(self, request):
        if request.unit != "IRR":
            raise ValueError("Invalid gateway amount unit")
        data = self._call(
            "request",
            amount=request.amount,
            currency="IRR",
            description="ServiceFlow payment",
            callback_url=request.callback_url,
            metadata={"order_id": request.order, "auto_verify": False},
        )
        code, authority = data.get("code"), data.get("authority")
        if code == 100 and self._valid(authority):
            return Session(Outcome.ACCEPTED, authority)
        return Session(Outcome.FAILED if type(code) is int and code in LIMITS else Outcome.UNKNOWN)

    def verify(self, authority, amount):
        if not self._valid(authority):
            return Verification(Outcome.MISMATCH)
        data = self._call("verify", amount=amount, authority=authority)
        code, reference, fee = data.get("code"), data.get("ref_id"), data.get("fee")
        if code in (100, 101) and type(reference) is int and 0 < reference < 10**32:
            return Verification(
                Outcome.VERIFIED,
                str(reference),
                fee if type(fee) is int and 0 <= fee <= 10**12 else None,
            )
        if code in (-50, -53):
            return Verification(Outcome.MISMATCH)
        return Verification(Outcome.UNKNOWN)

    def inquire(self, authority):
        if not self._valid(authority):
            return Outcome.UNKNOWN
        data = self._call("inquiry", authority=authority)
        if data.get("code") != 100:
            return Outcome.UNKNOWN
        return {
            "VERIFIED": Outcome.VERIFIED,
            "PAID": Outcome.ACCEPTED,
            "IN_BANK": Outcome.PENDING,
            "REVERSED": Outcome.FAILED,
        }.get(data.get("status"), Outcome.UNKNOWN)

    def recover(self, callback_url, amount):
        rows = self._call("unVerified").get("authorities")
        if not isinstance(rows, list) or len(rows) > 100:
            return ""
        matches = [
            row["authority"]
            for row in rows
            if isinstance(row, dict)
            and row.get("callback_url") == callback_url
            and type(row.get("amount")) is int
            and row["amount"] == amount
            and self._valid(row.get("authority"))
        ]
        return matches[0] if len(matches) == 1 else ""
