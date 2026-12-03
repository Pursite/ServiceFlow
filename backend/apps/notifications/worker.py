"""Short PostgreSQL claims around provider calls, with durable submission history."""

import logging
from datetime import timedelta
from random import uniform
from threading import Lock
from time import monotonic
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .contracts import (
    BOOKING_TEMPLATE,
    FINANCIAL_TEMPLATE,
    INVITATION_TEMPLATES,
    PAYMENT_TEMPLATE,
    DeliveryGuardRequest,
    DeliveryKeyUnavailable,
    DeliveryOutcome,
    GuardDecision,
    ProviderUnavailable,
    SMSMessage,
)
from .crypto import InvalidPayload, decrypt_message
from .models import (
    CLAIMED_STATES,
    LIVE_STATES,
    MAX_ATTEMPTS,
    Channel,
    DeliveryAttempt,
    NotificationDelivery,
    State,
)
from .registry import CapabilityRequest, current_registry, provider_for_route

LEASE = timedelta(seconds=30)
MIN_GUARD_TIME = timedelta(seconds=30)
TERMINAL_RETENTION = timedelta(hours=24)
# Keep proof of non-submission for the maximum invitation lifetime.
APPROVAL_CANCELLATION_RETENTION = timedelta(days=7)
BATCH_SIZE = 20
_last_alert = {}
_alert_lock = Lock()


def _clear_leases(row):
    row.dispatch_token = row.dispatch_until = row.worker_token = row.worker_until = None


def _reschedule(row, now, delay, code=""):
    _clear_leases(row)
    row.state = State.QUEUED
    row.next_attempt_at = now + delay
    row.outcome_code = code
    row.save(
        update_fields=[
            "state",
            "next_attempt_at",
            "outcome_code",
            "dispatch_token",
            "dispatch_until",
            "worker_token",
            "worker_until",
        ]
    )


def _finish(row, state, code, now):
    _clear_leases(row)
    row.state = state
    row.outcome_code = code
    row.finished_at = now
    row.envelope_version = row.key_id = row.nonce = row.ciphertext = None
    row.save(
        update_fields=[
            "state",
            "outcome_code",
            "finished_at",
            "envelope_version",
            "key_id",
            "nonce",
            "ciphertext",
            "dispatch_token",
            "dispatch_until",
            "worker_token",
            "worker_until",
        ]
    )


def _delivery_capabilities(row, message):
    return CapabilityRequest(
        message.destination,
        template=row.template,
        locale=row.locale,
        approved_sms=isinstance(message, SMSMessage) and message.approved_template is not None,
    )


def retire_unsubmitted_booking_sms(delivery_id, guard_ref, now):
    """Reserve a single replacement under the Booking transaction's domain locks."""
    row = (
        NotificationDelivery.objects.select_for_update(skip_locked=True)
        .filter(
            id=delivery_id,
            guard_ref=guard_ref,
            template=BOOKING_TEMPLATE,
            channel=Channel.SMS,
            state=State.QUEUED,
            outcome_code="provider_unavailable",
            attempt_count=0,
        )
        .first()
    )
    if row is None or row.attempts.exists():
        return False
    try:
        message = decrypt_message(row, keys=settings.AUTH_DELIVERY_KEYS)
    except DeliveryKeyUnavailable, InvalidPayload:
        return False
    try:
        current_registry().resolve(
            row.provider_route, channel=Channel.SMS, request=_delivery_capabilities(row, message)
        )
    except ProviderUnavailable:
        _finish(row, State.CANCELLED, "booking_sms_replaced", now)
        return True
    return False


def _has_uncertain_attempt(row):
    return row.attempts.filter(outcome=DeliveryOutcome.UNKNOWN).exists()


def _end_without_attempt(row, state, code, now):
    if _has_uncertain_attempt(row):
        _finish(row, State.UNKNOWN, "unresolved_submission", now)
    else:
        _finish(row, state, code, now)


def _claim(delivery_id):
    with transaction.atomic():
        row = (
            NotificationDelivery.objects.select_for_update(skip_locked=True)
            .filter(pk=delivery_id)
            .first()
        )
        now = timezone.now()
        if row is None or row.state != State.QUEUED or row.next_attempt_at > now:
            return None
        if row.expires_at <= now:
            _end_without_attempt(row, State.EXPIRED, "deadline_elapsed", now)
            return None
        _clear_leases(row)
        row.state = State.CLAIMED
        row.worker_token = uuid4()
        row.worker_until = now + LEASE
        row.save(
            update_fields=[
                "state",
                "dispatch_token",
                "dispatch_until",
                "worker_token",
                "worker_until",
            ]
        )
    return row


def _owned_row(delivery_id, token, state, now):
    return (
        NotificationDelivery.objects.select_for_update()
        .filter(pk=delivery_id, worker_token=token, state=state, worker_until__gt=now)
        .first()
    )


def _diagnostic(code):
    # The logger name is retained by the project's metadata-only formatter.
    with _alert_lock:
        now = monotonic()
        previous = _last_alert.get(code)
        if previous is not None and now - previous < 60:
            return
        _last_alert[code] = now
    logging.getLogger(f"serviceflow.notifications.{code}").warning(
        "Notification requires attention."
    )


def _resolve_claim(row, *, state=None, code, alert=False):
    with transaction.atomic():
        now = timezone.now()
        current = _owned_row(row.id, row.worker_token, State.CLAIMED, now)
        if current is None:
            return
        changed = current.outcome_code != code
        remaining = MIN_GUARD_TIME if current.guard_ref else timedelta()
        if state is not None:
            _end_without_attempt(current, state, code, now)
        elif current.expires_at <= now + remaining:
            _end_without_attempt(current, State.EXPIRED, "deadline_elapsed", now)
        else:
            # Preserve diagnostics across deferrals, so one row alerts once per condition.
            delay = timedelta(seconds=10 if alert else 2)
            _reschedule(current, now, delay, code)
    if alert and changed:
        _diagnostic(code)


def _idempotency_for(row, provider, now):
    window = getattr(provider, "idempotency_window", None)
    if not provider.supports_idempotency or not isinstance(window, timedelta) or window <= LEASE:
        return None, None
    first = row.attempts.order_by("number").first()
    if first is None:
        return row.id, now + window
    if first.provider_route != row.provider_route or first.idempotency_key != row.id:
        return None, None
    # A smaller advertised guarantee may shorten the original deadline.
    until = min(first.idempotency_until, first.started_at + window)
    return (row.id, until) if until > now + LEASE else (None, None)


def _mark_started(row, provider):
    with transaction.atomic():
        now = timezone.now()
        current = _owned_row(row.id, row.worker_token, State.CLAIMED, now)
        if current is None:
            return None
        minimum = MIN_GUARD_TIME if current.guard_ref else timedelta()
        if current.expires_at <= now + minimum:
            _end_without_attempt(current, State.EXPIRED, "deadline_elapsed", now)
            return None
        if current.attempt_count >= MAX_ATTEMPTS:
            _end_without_attempt(current, State.FAILED, "attempt_limit", now)
            return None

        idem_key, idem_until = _idempotency_for(current, provider, now)
        if _has_uncertain_attempt(current) and (idem_until is None or idem_until <= now + LEASE):
            _finish(current, State.UNKNOWN, "unresolved_submission", now)
            return None
        current.attempt_count += 1
        current.state = State.SENDING
        current.outcome_code = ""
        current.worker_until = now + LEASE
        current.save(update_fields=["attempt_count", "state", "outcome_code", "worker_until"])
        DeliveryAttempt.objects.create(
            delivery=current,
            number=current.attempt_count,
            provider_route=current.provider_route,
            started_at=now,
            idempotency_key=idem_key,
            idempotency_until=idem_until,
        )
    return current


def _record_outcome(row, outcome, now):
    attempt = row.attempts.get(number=row.attempt_count)
    prior_uncertain = _has_uncertain_attempt(row)
    uncertain = prior_uncertain or outcome == DeliveryOutcome.UNKNOWN
    delay = timedelta(seconds=uniform(5, min(15, 5 * 2**row.attempt_count)))
    next_attempt = now + delay
    minimum = MIN_GUARD_TIME if row.guard_ref else timedelta()
    retry = (
        outcome in (DeliveryOutcome.RETRYABLE_REJECTION, DeliveryOutcome.UNKNOWN)
        and row.attempt_count < MAX_ATTEMPTS
        and next_attempt + minimum < row.expires_at
        and (
            not uncertain
            or (
                attempt.idempotency_until is not None
                and next_attempt + LEASE < attempt.idempotency_until
            )
        )
    )
    attempt.completed_at = now
    attempt.outcome = outcome
    attempt.retryable = retry
    attempt.save(update_fields=["completed_at", "outcome", "retryable"])
    if outcome == DeliveryOutcome.ACCEPTED:
        _finish(row, State.ACCEPTED, outcome, now)
    elif retry:
        _reschedule(row, now, delay, outcome)
    elif uncertain:
        _finish(row, State.UNKNOWN, "unresolved_submission", now)
    else:
        _finish(row, State.FAILED, outcome, now)


def process_delivery(
    delivery_id,
    *,
    check_guard,
    resolve_provider=None,
    check_invitation=None,
    check_booking=None,
    check_financial=None,
    check_payment=None,
):
    if transaction.get_connection().in_atomic_block:
        raise RuntimeError("Delivery must run outside a PostgreSQL transaction.")
    row = _claim(delivery_id)
    if row is None:
        return
    try:
        message = decrypt_message(row, keys=settings.AUTH_DELIVERY_KEYS)
    except DeliveryKeyUnavailable:
        _resolve_claim(row, code="delivery_key_unavailable", alert=True)
        return
    except InvalidPayload:
        _resolve_claim(row, state=State.FAILED, code="invalid_payload", alert=True)
        return

    try:
        if resolve_provider is None:
            provider = provider_for_route(
                row.provider_route,
                channel=row.channel,
                request=_delivery_capabilities(row, message),
            )
        else:
            provider = resolve_provider(row.provider_route)
    except ProviderUnavailable:
        _resolve_claim(row, code="provider_unavailable", alert=True)
        return

    invitation = row.template in INVITATION_TEMPLATES
    booking = row.template == BOOKING_TEMPLATE
    financial = row.template in (FINANCIAL_TEMPLATE, PAYMENT_TEMPLATE)
    if row.guard_ref is not None and not (invitation or booking or financial):
        decision = check_guard(
            DeliveryGuardRequest(
                delivery_id=row.id,
                guard_ref=row.guard_ref,
                channel=row.channel,
                expires_at=row.expires_at,
                recipient=message.destination,
            )
        )
        if decision == GuardDecision.CANCEL:
            _resolve_claim(row, state=State.CANCELLED, code="guard_cancelled")
            return
        if decision != GuardDecision.SEND:
            _resolve_claim(row, code="guard_unavailable")
            return

    if invitation or booking or financial:
        domain_guard = {
            BOOKING_TEMPLATE: check_booking,
            FINANCIAL_TEMPLATE: check_financial,
            PAYMENT_TEMPLATE: check_payment,
        }.get(row.template, check_invitation)
        if domain_guard is None or row.guard_ref is None:
            _resolve_claim(row, code="guard_unavailable", alert=True)
            return
        with transaction.atomic():
            decision = domain_guard(
                DeliveryGuardRequest(
                    delivery_id=row.id,
                    guard_ref=row.guard_ref,
                    channel=row.channel,
                    expires_at=row.expires_at,
                    recipient=message.destination,
                )
            )
            if decision == GuardDecision.CANCEL:
                _resolve_claim(row, state=State.CANCELLED, code="guard_cancelled")
                return
            if decision == GuardDecision.AWAITING_APPROVAL:
                _resolve_claim(
                    row,
                    state=State.CANCELLED if not row.attempt_count else None,
                    code=GuardDecision.AWAITING_APPROVAL,
                )
                return
            if decision != GuardDecision.SEND:
                _resolve_claim(row, code="guard_unavailable")
                return
            started = _mark_started(row, provider)
    else:
        started = _mark_started(row, provider)
    if started is None:
        return
    now = timezone.now()
    if min(started.expires_at, started.worker_until) <= now:
        # No provider call was made. The persisted start still lets a reaper
        # make the conservative decision if this process stops here.
        outcome = DeliveryOutcome.RETRYABLE_REJECTION
    else:
        try:
            outcome = DeliveryOutcome(provider.send(message))
        except Exception:
            outcome = DeliveryOutcome.UNKNOWN
            _diagnostic("provider_outcome_unknown")
    with transaction.atomic():
        now = timezone.now()
        current = _owned_row(started.id, started.worker_token, State.SENDING, now)
        if current is not None:
            _record_outcome(current, outcome, now)


def reap_expired():
    now = timezone.now()
    with transaction.atomic():
        rows = list(
            NotificationDelivery.objects.select_for_update(skip_locked=True)
            .filter(state__in=LIVE_STATES)
            .filter(Q(expires_at__lte=now) | Q(state__in=CLAIMED_STATES, worker_until__lte=now))
            .order_by("expires_at", "id")[:BATCH_SIZE]
        )
        for row in rows:
            if row.state == State.SENDING:
                _record_outcome(row, DeliveryOutcome.UNKNOWN, now)
            elif row.expires_at <= now:
                _end_without_attempt(row, State.EXPIRED, "deadline_elapsed", now)
            else:
                _reschedule(row, now, timedelta(), "claim_expired")
    with transaction.atomic():
        stale = list(
            NotificationDelivery.objects.select_for_update(skip_locked=True)
            .filter(is_legacy=False, finished_at__lte=now - TERMINAL_RETENTION)
            .exclude(
                state=State.CANCELLED,
                outcome_code=GuardDecision.AWAITING_APPROVAL,
                finished_at__gt=now - APPROVAL_CANCELLATION_RETENTION,
            )
            .order_by("finished_at", "id")
            .values_list("id", flat=True)[:BATCH_SIZE]
        )
        if stale:
            NotificationDelivery.objects.filter(pk__in=stale).delete()
