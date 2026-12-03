"""Authenticated payment commands and atomic application of trusted receipts."""

from datetime import timedelta

from django.db import connection, transaction

from apps.accounts.services.authentication import lock_public_session, public_user
from apps.bookings import calendar, occupancy
from apps.bookings import services as bookings
from apps.bookings.models import AdmissionMode
from apps.bookings.models import State as BookingState
from apps.bookings.payments_boundary import VerifiedDeposit, confirm_locked
from apps.tenants.models import Membership, MemberStatus, Role, Tenant
from apps.tenants.services import check_revision, fail
from apps.wallets import services as wallets
from apps.wallets.eligibility import require_new_booking
from apps.wallets.models import Wallet
from apps.wallets.policy import deposit_amount, now_db, validate_top_up

from .configuration import checkout_enabled, config, digest, synthetic_target
from .models import (
    Disposition,
    Method,
    PaymentApplication,
    PaymentAttempt,
    PaymentCommand,
    PaymentIntent,
    PaymentNoticeIntent,
    PaymentReceipt,
    Purpose,
    State,
)

TERMS_VERSION = 1
FINAL_MARGIN = timedelta(seconds=30)
TERMINAL_ATTEMPTS = (State.FAILED, State.CANCELLED, State.VERIFIED)


def _timeout():
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '3s'")
        cursor.execute("SET LOCAL statement_timeout = '5s'")


def scalar(sql, *args):
    with connection.cursor() as cursor:
        cursor.execute(sql, args)
        return cursor.fetchone()[0]


def booking_locks(booking_id, request=None):
    snapshot = bookings._snapshot(
        booking_id, request.user.pk if request else None, platform=request is None
    )
    if request and snapshot["customer_id"] != request.user.pk:
        fail("not_found", 404)
    scope = bookings.lock_scope(
        snapshot["tenant_id"],
        snapshot["staff_profile_id"],
        snapshot["customer_id"],
        request=request,
    )
    from apps.bookings.models import BookingItem

    calendar.locked_offerings(
        scope.tenant.pk,
        scope.profile.pk,
        list(
            BookingItem.objects.filter(booking_id=booking_id).values_list("offering_id", flat=True)
        ),
    )
    rows = bookings._lock_bookings(scope, target=booking_id)
    return scope, next(row for row in rows if row.pk == booking_id)


def _owner(tenant_id, user_id, *, locked=False):
    base = Membership.objects.filter(
        tenant_id=tenant_id, user_id=user_id, role=Role.OWNER, status=MemberStatus.ACTIVE
    )
    if locked:
        base = base.select_for_update()
    if not base.first():
        fail("not_found", 404)


def _tenant_lock(tenant_id):
    tenant = Tenant.objects.select_for_update().filter(pk=tenant_id).first()
    if not tenant:
        fail("not_found", 404)
    return tenant


def _check_booking(scope, booking, now):
    if booking.admission_mode != AdmissionMode.CHECKOUT:
        fail("payment_unavailable", 503)
    if booking.state != BookingState.HELD or now >= booking.hold_expires_at:
        fail("booking_hold_elapsed")
    if (
        now >= bookings.prep_start(booking)
        or not calendar.provider_safety(scope.tenant, scope.profile, scope.provider)
        or not public_user(scope.customer)
        or not calendar.compatible(booking, active_only=True)
    ):
        fail("booking_admission_unavailable")
    require_new_booking(booking.tenant_id, now=now)


def _check_occupancy(booking, now):
    occupancy.assert_free(
        booking.provider_id,
        booking.customer_id,
        calendar.frozen_bundle(booking),
        booking.starts_at,
        now=now,
        exclude=booking.pk,
    )


def fits_before_initiation(profile, hold_expires_at, now, timeout):
    window = profile.capabilities.payment_window
    return bool(
        window and now + timedelta(seconds=timeout) + window + FINAL_MARGIN <= hold_expires_at
    )


def fits_redirect(profile, hold_expires_at, now, provider_expires_at):
    window = profile.capabilities.payment_window
    return bool(
        window
        and provider_expires_at
        and now < provider_expires_at
        and now + FINAL_MARGIN < hold_expires_at
        and provider_expires_at + FINAL_MARGIN <= hold_expires_at
    )


def gateway_profile(amount):
    conf = config()
    profile = conf.default
    if (
        not conf.enabled
        or profile is None
        or not (
            (conf.live and not profile.sandbox and not profile.provider == "fake")
            or (synthetic_target() and (profile.sandbox or profile.provider == "fake"))
        )
    ):
        fail("payment_unavailable", 503)
    try:
        profile.capabilities.encode(amount)
    except ValueError:
        fail("payment_unavailable", 409)
    return profile


def _replay(actor, key, fingerprint):
    prior = (
        PaymentCommand.objects.select_related("attempt__intent")
        .filter(actor=actor, key=key)
        .first()
    )
    if prior and prior.fingerprint != fingerprint:
        fail("idempotency_conflict")
    return prior.attempt if prior else None


def _remember(actor, key, fingerprint, attempt):
    PaymentCommand.objects.create(actor=actor, key=key, fingerprint=fingerprint, attempt=attempt)


def _new_attempt(intent, method, profile, now):
    params = {}
    if method == Method.GATEWAY:
        conf = config()
        if not conf.callback_keys:
            fail("payment_unavailable", 503)
        params = dict(
            provider=profile.provider,
            profile=profile.token,
            merchant_namespace=profile.namespace,
            gateway_unit=profile.capabilities.unit,
            gateway_amount=profile.capabilities.encode(intent.amount_tomans),
            callback_key=next(iter(conf.callback_keys)),
            callback_origin=conf.public_origin,
            synthetic=profile.provider == "fake" or profile.sandbox,
        )
    else:
        params["synthetic"] = synthetic_target()
    return PaymentAttempt.objects.create(
        intent=intent, method=method, created_at=now, next_check_at=now, **params
    )


def _intent_data(request, actor, purpose, amount, now, *, locale):
    return dict(
        payer=actor,
        purpose=purpose,
        amount_tomans=amount,
        created_at=now,
        terms_version=TERMS_VERSION,
        locale=locale,
        correlation_id=request.correlation_id,
    )


@transaction.atomic
def start_top_up(request, tenant_id, amount, key, *, locale):
    _timeout()
    actor = lock_public_session(request)
    validate_top_up(amount)
    if tenant_id is not None:
        _tenant_lock(tenant_id)
        _owner(tenant_id, actor.pk, locked=True)
    fingerprint = digest(("top_up", str(tenant_id), amount, TERMS_VERSION))
    if prior := _replay(actor, key, fingerprint):
        return prior, True
    profile = gateway_profile(amount)
    where = {"tenant_id": tenant_id} if tenant_id else {"user": actor}
    wallet = Wallet.objects.get(**where)
    purpose = Purpose.TENANT_TOP_UP if tenant_id else Purpose.PERSONAL_TOP_UP
    now = now_db()
    intent = PaymentIntent.objects.create(
        tenant_id=tenant_id,
        wallet=wallet,
        **_intent_data(request, actor, purpose, amount, now, locale=locale),
    )
    attempt = _new_attempt(intent, Method.GATEWAY, profile, now)
    _remember(actor, key, fingerprint, attempt)
    return attempt, False


def _lock_balances(intent, *, method, returning=False):
    wallets_query = Wallet.objects.filter(user_id=intent.payer_id)
    if intent.tenant_id and not returning:
        wallets_query = wallets_query | Wallet.objects.filter(tenant_id=intent.tenant_id)
    wallet_ids = list(wallets_query.select_for_update().order_by("pk").values_list("pk", flat=True))
    from apps.wallets.models import LedgerAccount

    accounts = LedgerAccount.objects.filter(wallet_id__in=wallet_ids)
    # The existing Wallets reserve operation locks the clearing account for both methods.
    if method == Method.GATEWAY or intent.booking_id:
        accounts = accounts | LedgerAccount.objects.filter(wallet__isnull=True)
    list(accounts.select_for_update().order_by("pk").values_list("pk", flat=True))


def verified_deposit(reference):
    receipt = PaymentReceipt.objects.select_related("attempt__intent").filter(pk=reference).first()
    if not receipt or receipt.attempt.state != State.VERIFIED:
        fail("booking_verification_unavailable", 503)
    intent = receipt.attempt.intent
    if intent.booking_id is None:
        fail("booking_receipt_conflict")
    return VerifiedDeposit(
        reference,
        intent.booking_id,
        receipt.principal_tomans,
        intent.price_unit,
        intent.accepted_total_tomans,
        intent.deposit_policy,
    )


def _register_application(receipt, intent, disposition, operation_id, event_id=None):
    now = now_db()
    application = PaymentApplication.objects.create(
        receipt=receipt,
        intent=intent,
        disposition=disposition,
        operation_id=operation_id,
        booking_event_id=event_id,
        recorded_at=now,
    )
    if disposition != Disposition.BOOKING:
        PaymentNoticeIntent.objects.create(
            application=application,
            recipient_id=intent.payer_id,
            due_at=now,
            expires_at=now + timedelta(hours=24),
        )
    return application


def _apply_booking(scope, booking, receipt, *, alt):
    intent = receipt.attempt.intent
    if alt:
        # Lock the union once. A definitive rejection may credit the personal wallet.
        _lock_balances(intent, method=receipt.attempt.method)
    event = confirm_locked(scope, booking, receipt.pk, verified_deposit)
    if event.kind == "confirmed":
        scalar("SELECT public.payments_stage_evidence(%s, 'BOOKING')", receipt.pk)
        operation = wallets.apply_booking_event(event.pk)
        return _register_application(receipt, intent, Disposition.BOOKING, operation.pk, event.pk)
    if not alt or event.kind != "confirmation_reconciliation_required":
        fail("booking_admission_unavailable")
    scalar("SELECT public.payments_stage_evidence(%s, 'BOOKING_RETURN')", receipt.pk)
    operation = wallets.return_booking_payment(receipt.pk)
    return _register_application(
        receipt, intent, Disposition.ALTERNATIVE_CREDIT, operation.pk, event.pk
    )


@transaction.atomic
def start_booking(request, booking_id, method, revision, key, *, locale):
    _timeout()
    scope, booking = booking_locks(booking_id, request)
    fingerprint = digest(("booking", str(booking_id), method, revision, TERMS_VERSION))
    if prior := _replay(scope.actor, key, fingerprint):
        return prior, True
    if not checkout_enabled():
        fail("payment_unavailable", 503)
    check_revision(booking, revision)
    now = now_db()
    _check_booking(scope, booking, now)
    amount = deposit_amount(booking.total_tomans)
    intent, _ = PaymentIntent.objects.select_for_update().get_or_create(
        booking=booking,
        defaults=dict(
            tenant_id=booking.tenant_id,
            accepted_total_tomans=booking.total_tomans,
            deposit_policy=booking.deposit_policy,
            **_intent_data(
                request, scope.actor, Purpose.BOOKING_DEPOSIT, amount, now, locale=locale
            ),
        ),
    )
    if intent.attempts.exclude(state__in=(State.FAILED, State.CANCELLED)).exists():
        fail("payment_in_progress")
    profile = None
    if method == Method.GATEWAY:
        profile = gateway_profile(amount)
        if not fits_before_initiation(profile, booking.hold_expires_at, now, config().timeout):
            fail("checkout_window_unavailable")
    attempt = _new_attempt(intent, method, profile, now)
    _remember(scope.actor, key, fingerprint, attempt)
    if method == Method.WALLET:
        _lock_balances(intent, method=method)
        now = now_db()
        _check_booking(scope, booking, now)
        _check_occupancy(booking, now)
        receipt_id = scalar("SELECT public.payments_issue_local(%s)", attempt.pk)
        receipt = PaymentReceipt.objects.select_related("attempt__intent").get(pk=receipt_id)
        _apply_booking(scope, booking, receipt, alt=False)
        attempt.refresh_from_db()
    return attempt, False


def authorized_intent(actor, identifier):
    intent = (
        PaymentIntent.objects.filter(payer=actor, pk=identifier).select_related("booking").first()
    )
    if intent is None:
        fail("not_found", 404)
    if intent.purpose == Purpose.TENANT_TOP_UP:
        _owner(intent.tenant_id, actor.pk)
    return intent


@transaction.atomic
def recover(request, identifier, revision, key):
    _timeout()
    snapshot = authorized_intent(request.user, identifier)
    booking = None
    if snapshot.booking_id:
        scope, booking = booking_locks(snapshot.booking_id, request)
        actor = scope.actor
    else:
        actor = lock_public_session(request)
        if snapshot.tenant_id:
            _tenant_lock(snapshot.tenant_id)
            _owner(snapshot.tenant_id, actor.pk, locked=True)
    fingerprint = digest(("recover", str(identifier), revision))
    if prior := _replay(actor, key, fingerprint):
        return prior, True
    intent = PaymentIntent.objects.select_for_update().get(pk=identifier)
    attempt = intent.attempts.select_for_update().order_by("-created_at", "-id").first()
    if attempt is None:
        fail("not_found", 404)
    check_revision(attempt, revision)
    if attempt.state == State.FAILED:
        profile = gateway_profile(intent.amount_tomans)
        now = now_db()
        if booking:
            _check_booking(scope, booking, now)
            if not fits_before_initiation(profile, booking.hold_expires_at, now, config().timeout):
                fail("checkout_window_unavailable")
        attempt = _new_attempt(intent, Method.GATEWAY, profile, now)
    elif attempt.state not in TERMINAL_ATTEMPTS and attempt.method == Method.GATEWAY:
        # Recovery wakes an existing verification; checkout initiation has its own command.
        attempt.next_check_at = now_db()
        attempt.save(update_fields=["next_check_at"])
    _remember(actor, key, fingerprint, attempt)
    return attempt, False


@transaction.atomic
def apply_external(identifier):
    _timeout()
    snapshot = PaymentReceipt.objects.select_related("attempt__intent").get(pk=identifier)
    target = snapshot.attempt.intent
    scope = booking = None
    if target.booking_id:
        scope, booking = booking_locks(target.booking_id)
    else:
        from apps.accounts.models import User

        User.objects.select_for_update().get(pk=target.payer_id)
        if target.tenant_id:
            _tenant_lock(target.tenant_id)
            _owner(target.tenant_id, target.payer_id, locked=True)
    intent = PaymentIntent.objects.select_for_update().get(pk=target.pk)
    attempt = PaymentAttempt.objects.select_for_update().get(pk=snapshot.attempt_id)
    receipt = PaymentReceipt.objects.select_for_update().get(pk=identifier)
    receipt.attempt = attempt
    attempt.intent = intent
    if prior := PaymentApplication.objects.filter(receipt=receipt).first():
        return prior
    if attempt.method != Method.GATEWAY or attempt.state != State.VERIFIED:
        fail("payment_unavailable", 503)
    if booking:
        return _apply_booking(scope, booking, receipt, alt=True)
    if PaymentApplication.objects.filter(intent=intent, disposition=Disposition.TOP_UP).exists():
        from .worker import record_case

        record_case(attempt.pk, "duplicate_verified_top_up")
        return None
    _lock_balances(intent, method=attempt.method)
    scalar("SELECT public.payments_stage_evidence(%s, 'TOP_UP')", receipt.pk)
    operation = wallets.record_verified_top_up(receipt.pk)
    return _register_application(receipt, intent, Disposition.TOP_UP, operation.pk)
