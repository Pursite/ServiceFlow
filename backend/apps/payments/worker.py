"""Leased provider work and recoverable local application."""

from datetime import timedelta
from time import monotonic
from uuid import uuid4

from django.db import DatabaseError, IntegrityError, transaction

from apps.tenants.services import TenantError
from apps.wallets.policy import now_db

from .callbacks import callback_url
from .configuration import config
from .contracts import Outcome, Start
from .models import (
    Method,
    PaymentApplication,
    PaymentAttempt,
    PaymentCallback,
    PaymentIntent,
    PaymentReceipt,
    ReconciliationCase,
    State,
)
from .services import (
    TERMINAL_ATTEMPTS,
    _check_booking,
    _timeout,
    apply_external,
    booking_locks,
    fits_before_initiation,
    fits_redirect,
    scalar,
)

CLAIM_PERIOD = timedelta(seconds=40)
OPEN = (
    State.CREATED,
    State.INITIATING,
    State.AWAITING_CUSTOMER,
    State.AWAITING_VERIFICATION,
    State.UNKNOWN,
)


def record_case(attempt_id, reason):
    return ReconciliationCase.objects.get_or_create(
        attempt_id=attempt_id, reason=reason, defaults={"opened_at": now_db()}
    )[0]


def _transition(attempt, state):
    if state != attempt.state:
        attempt.state = state
        attempt.revision += 1


def _backoff(checks):
    return timedelta(seconds=min(3600, 5 * 2 ** min(checks, 10)))


def late_signal(attempt):
    return (
        attempt.state == State.FAILED
        and attempt.authority
        and PaymentCallback.objects.filter(
            attempt=attempt, signal="OK", received_at__gte=attempt.next_check_at
        ).exists()
    )


@transaction.atomic
def claim(identifier):
    _timeout()
    snapshot = PaymentAttempt.objects.select_related("intent").get(pk=identifier)
    booking = None
    if snapshot.state == State.CREATED and snapshot.intent.booking_id:
        scope, booking = booking_locks(snapshot.intent.booking_id)
        PaymentIntent.objects.select_for_update().get(pk=snapshot.intent_id)
    row = PaymentAttempt.objects.select_for_update(skip_locked=True).filter(pk=identifier).first()
    now = now_db()
    if not row or row.next_check_at > now:
        return None
    if row.state in TERMINAL_ATTEMPTS and not late_signal(row):
        return None
    if row.claim and row.claimed_until > now:
        return None
    configured = config()
    profile = configured.profiles.get(row.profile)
    gateway = (
        configured.gateway(row.profile)
        if profile and row.merchant_namespace == profile.namespace
        else None
    )
    if gateway is None or callback_url(row) is None:
        record_case(row.pk, "historical_profile_unavailable")
        row.next_check_at = now + _backoff(row.checks)
        row.checks += 1
        row.save(update_fields=["next_check_at", "checks"])
        return None
    creating = row.state == State.CREATED
    if creating:
        if not configured.enabled:
            return None
        if booking:
            try:
                _check_booking(scope, booking, now)
            except TenantError as error:
                if error.code not in {
                    "booking_hold_elapsed",
                    "booking_admission_unavailable",
                    "payment_unavailable",
                }:
                    raise
                _transition(row, State.CANCELLED)
                row.save(update_fields=["state", "revision"])
                return None
            if not fits_before_initiation(
                profile, booking.hold_expires_at, now, configured.timeout
            ):
                record_case(row.pk, "checkout_window_unavailable")
                _transition(row, State.CANCELLED)
                row.save(update_fields=["state", "revision"])
                return None
        elif row.intent.booking_id:
            # Snapshot changed while waiting for locks.
            return None
        row.initiated_at = now
        _transition(row, State.INITIATING)
    elif row.state == State.INITIATING:
        # A previous process may have submitted successfully before it lost its response.
        record_case(row.pk, "unknown_initiation")
        _transition(row, State.UNKNOWN)
    row.claim = uuid4()
    row.claimed_until = now + CLAIM_PERIOD
    row.checks += 1
    row.save()
    return row, profile, gateway, creating


def _locked_claim(snapshot):
    return (
        PaymentAttempt.objects.select_for_update()
        .filter(pk=snapshot.pk, claim=snapshot.claim)
        .first()
    )


def _release(row, now):
    row.claim = row.claimed_until = None
    row.next_check_at = now + _backoff(row.checks)
    row.save()


@transaction.atomic
def store_initiation(snapshot, profile, result):
    _timeout()
    row = _locked_claim(snapshot)
    if row is None:
        return
    now = now_db()
    if result.outcome == Outcome.ACCEPTED and result.authority:
        row.authority = result.authority
        expires = result.expires_at
        if expires is None and profile.capabilities.payment_window:
            # Use a conservative latest expiry when the provider supplies a bounded window.
            expires = now + profile.capabilities.payment_window
        row.provider_expires_at = expires
        booking = row.intent.booking
        if booking:
            live = booking.state == "HELD" and fits_redirect(
                profile, booking.hold_expires_at, now, expires
            )
            if live:
                row.redirect_until = min(booking.hold_expires_at - timedelta(seconds=30), expires)
            else:
                record_case(row.pk, "checkout_window_unavailable")
        else:
            row.redirect_until = expires
        _transition(row, State.AWAITING_CUSTOMER)
    elif result.outcome == Outcome.FAILED:
        _transition(row, State.FAILED)
    else:
        _transition(row, State.UNKNOWN)
        record_case(row.pk, "unknown_initiation")
    _release(row, now)


@transaction.atomic
def _remember_recovery(snapshot, authority):
    _timeout()
    row = _locked_claim(snapshot)
    if row is None:
        return None
    if authority:
        row.authority = authority
        _transition(row, State.AWAITING_VERIFICATION)
        row.save(update_fields=["authority", "state", "revision"])
    return row


@transaction.atomic
def store_verification(snapshot, outcome):
    _timeout()
    row = _locked_claim(snapshot)
    if row is None:
        return None
    if outcome.outcome == Outcome.VERIFIED and outcome.reference:
        receipt = scalar(
            "SELECT public.payments_issue_external(%s, %s, %s, %s, %s, %s, %s)",
            row.pk,
            row.profile,
            row.authority,
            row.gateway_amount,
            row.gateway_unit,
            outcome.reference,
            outcome.fee,
        )
        return receipt
    if row.state == State.FAILED:
        if outcome.outcome != Outcome.FAILED:
            record_case(row.pk, "late_verification_unknown")
    elif outcome.outcome == Outcome.FAILED:
        _transition(row, State.FAILED)
    elif outcome.outcome == Outcome.MISMATCH:
        _transition(row, State.UNKNOWN)
        record_case(row.pk, "verification_mismatch")
    elif outcome.outcome == Outcome.UNKNOWN:
        _transition(row, State.UNKNOWN)
        record_case(row.pk, "verification_unknown")
    else:
        _transition(row, State.AWAITING_VERIFICATION)
    _release(row, now_db())
    return None


def process_attempt(identifier):
    job = claim(identifier)
    if job is None:
        return
    attempt, profile, gateway, initiating = job
    callback = callback_url(attempt)
    if initiating:
        # A Booking hold can elapse between the committed claim and the outbound send.
        if attempt.intent.booking_id and not fits_before_initiation(
            profile, attempt.intent.booking.hold_expires_at, now_db(), config().timeout
        ):
            from .contracts import Session

            store_initiation(attempt, profile, Session(Outcome.FAILED))
            return
        try:
            store_initiation(
                attempt,
                profile,
                gateway.initiate(
                    Start(attempt.gateway_amount, attempt.gateway_unit, callback, attempt.pk.hex)
                ),
            )
        except IntegrityError as error:
            _collision(attempt, error)
        return
    authority = attempt.authority
    if not authority and profile.capabilities.correlation_lookup:
        authority = gateway.recover(callback, attempt.gateway_amount)
        if authority:
            try:
                attempt = _remember_recovery(attempt, authority)
            except IntegrityError as error:
                _collision(attempt, error)
                return
            if attempt is None:
                return
    from .contracts import Verification

    signal = PaymentCallback.objects.filter(attempt=attempt, signal="OK").exists()
    if not authority:
        verification = Verification(Outcome.UNKNOWN)
    elif signal and attempt.checks <= 2:
        verification = gateway.verify(authority, attempt.gateway_amount)
    else:
        state = gateway.inquire(authority) if profile.capabilities.inquiry else Outcome.ACCEPTED
        verification = (
            gateway.verify(authority, attempt.gateway_amount)
            if state in (Outcome.ACCEPTED, Outcome.VERIFIED)
            else Verification(state)
        )
    try:
        receipt = store_verification(attempt, verification)
    except IntegrityError as error:
        _collision(attempt, error)
        return
    if receipt:
        process_receipt(receipt)


@transaction.atomic
def _collision(snapshot, error):
    name = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
    if name not in ("payment_authority_uq", "payment_external_transaction_uq"):
        raise error
    row = _locked_claim(snapshot)
    if row:
        if row.state != State.FAILED:
            _transition(row, State.UNKNOWN)
        record_case(row.pk, "duplicate_provider_identity")
        _release(row, now_db())


@transaction.atomic
def defer_receipt(identifier, reason):
    receipt = (
        PaymentReceipt.objects.select_for_update(skip_locked=True).filter(pk=identifier).first()
    )
    if receipt is None or PaymentApplication.objects.filter(receipt=receipt).exists():
        return
    if reason:
        record_case(receipt.attempt_id, reason)
    receipt.apply_attempts += 1
    receipt.next_apply_at = now_db() + _backoff(receipt.apply_attempts)
    receipt.save(update_fields=["apply_attempts", "next_apply_at"])


def process_receipt(identifier):
    try:
        result = apply_external(identifier)
    except TenantError, DatabaseError:
        defer_receipt(identifier, "local_application_pending")
    else:
        if result is None:
            defer_receipt(identifier, None)
        else:
            ReconciliationCase.objects.filter(
                attempt_id=result.receipt.attempt_id, resolved_at__isnull=True
            ).update(resolved_at=now_db())


def maintain(limit, *, seconds=45):
    from django.db.models import Exists, OuterRef, Q

    from .delivery import relay_due

    stop = monotonic() + seconds
    now = now_db()
    receipts = list(
        PaymentReceipt.objects.filter(
            attempt__method=Method.GATEWAY,
            paymentapplication__isnull=True,
            next_apply_at__lte=now,
        )
        .order_by("next_apply_at", "id")
        .values_list("pk", flat=True)[:limit]
    )
    attempts = list(
        PaymentAttempt.objects.annotate(
            late_callback=Exists(
                PaymentCallback.objects.filter(
                    attempt_id=OuterRef("pk"),
                    signal="OK",
                    received_at__gte=OuterRef("next_check_at"),
                )
            )
        )
        .filter(
            Q(claimed_until__isnull=True) | Q(claimed_until__lte=now),
            Q(state__in=OPEN) | Q(state=State.FAILED, late_callback=True, authority__isnull=False),
            method=Method.GATEWAY,
            next_check_at__lte=now,
        )
        .order_by("next_check_at", "id")
        .values_list("pk", flat=True)[:limit]
    )
    processed = {"receipts": 0, "attempts": 0, "notices": 0, "deferred": 0}
    # Rotate through work classes so an older class cannot exhaust each batch.
    from itertools import zip_longest

    for receipt, attempt in zip_longest(receipts, attempts):
        for identifier, fn, label in (
            (receipt, process_receipt, "receipts"),
            (attempt, process_attempt, "attempts"),
        ):
            if not identifier or monotonic() + config().timeout * 2 + 5 >= stop:
                continue
            try:
                fn(identifier)
            except TenantError, DatabaseError:
                processed["deferred"] += 1
            else:
                processed[label] += 1
    if monotonic() < stop:
        processed["notices"] = relay_due(limit, stop)
    return processed
