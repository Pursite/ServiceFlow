from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils.crypto import constant_time_compare

from apps.accounts.services.authentication import lock_public_session, public_user
from apps.accounts.site_owner import is_site_owner
from apps.catalog.tenant_selectors import display_text
from apps.scheduling import engine
from apps.scheduling.models import SchedulingPolicy
from apps.tenants import medical
from apps.tenants.models import Membership, MemberStatus, Role, StaffProfile, Tenant
from apps.tenants.services import TenantError, check_revision, fail
from apps.wallets.eligibility import require_new_booking

from . import calendar, events, occupancy
from .models import (
    MIN_TOTAL,
    AdmissionMode,
    Booking,
    BookingChangeRequest,
    BookingItem,
    ChangeState,
    ChangeType,
    FinancialAction,
    State,
)

User = get_user_model()
HOLD_LIFETIME = timedelta(minutes=12)
REQUEST_LIFETIME = timedelta(hours=24)


def now_db():
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def preview_enabled():
    return getattr(settings, "BOOKINGS_PREVIEW_HOLDS", False) and not settings.PRODUCTION


def checkout_enabled():
    from apps.payments.configuration import checkout_enabled as enabled

    return enabled()


def hold_creation_enabled():
    return preview_enabled() or checkout_enabled()


def _owner(tenant_id):
    return (
        Membership.objects.filter(
            tenant_id=tenant_id,
            role=Role.OWNER,
            status=MemberStatus.ACTIVE,
        )
        .values_list("user_id", flat=True)
        .first()
    )


@dataclass(frozen=True)
class Scope:
    tenant: Tenant
    profile: StaffProfile
    policy: SchedulingPolicy
    provider: User
    customer: User
    owner: User | None
    actor: User | None


def lock_scope(tenant_id, profile_id, customer_id, *, request=None, platform=False):
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '3s'")
    provider_id = (
        Membership.objects.filter(pk=profile_id, tenant_id=tenant_id)
        .values_list("user_id", flat=True)
        .first()
    )
    if provider_id is None:
        fail("not_found", 404)
    owner_id = _owner(tenant_id)
    ids = {provider_id, customer_id}
    if owner_id is not None:
        ids.add(owner_id)
    if request is not None:
        ids.add(request.user.pk)
    medical.lock_catalog_policy()
    actor = None
    if request is not None and not platform:
        actor = lock_public_session(request, other_users=ids)
    users = {
        row.pk: row for row in User.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    }
    if len(users) != len(ids):
        fail("not_found", 404)
    if platform:
        from django.contrib.sessions.models import Session

        actor = users[request.user.pk]
        stored = Session.objects.select_for_update().filter(pk=request.session.session_key).first()
        if (
            stored is None
            or stored.expire_date <= now_db()
            or stored.get_decoded().get("_auth_user_id") != str(actor.pk)
            or not constant_time_compare(
                stored.get_decoded().get("_auth_user_hash", ""),
                actor.get_session_auth_hash(),
            )
            or not is_site_owner(actor)
            or not actor.has_perm("bookings.recover_provider_booking")
        ):
            fail("forbidden", 403)
    tenant = Tenant.objects.select_for_update().filter(pk=tenant_id).first()
    if tenant is None:
        fail("not_found", 404)
    members = {
        member.pk: member
        for member in Membership.objects.select_for_update()
        .filter(tenant_id=tenant_id, user_id__in=ids)
        .order_by("pk")
    }
    if _owner(tenant_id) != owner_id:
        fail("booking_check_unavailable", 503, retry_after=1)
    member = members.get(profile_id)
    if member is None or member.user_id != provider_id:
        fail("not_found", 404)
    profile = StaffProfile.objects.select_for_update().get(pk=profile_id)
    profile.membership = member
    policy = SchedulingPolicy.objects.select_for_update().filter(pk=profile_id).first()
    return Scope(
        tenant,
        profile,
        policy or SchedulingPolicy(revision=0),
        users[provider_id],
        users[customer_id],
        users.get(owner_id),
        actor,
    )


def _lock_bookings(scope, *, target=None):
    from django.db.models import Q

    ids = (scope.customer.pk, scope.provider.pk)
    holds = Q(state=State.HELD) & (Q(customer_id__in=ids) | Q(provider_id__in=ids))
    return list(Booking.objects.select_for_update().filter(holds | Q(pk=target)).order_by("pk"))


def prep_start(booking):
    return booking.starts_at - engine.MINUTE * booking.preparation_minutes


def _transition(booking, state, now):
    booking.state = state
    booking.terminated_at = now
    booking.revision += 1
    booking.save(update_fields=["state", "terminated_at", "revision"])
    occupancy.sync(booking)


def expire_hold(booking, now):
    if booking.state != State.HELD or now < booking.hold_expires_at:
        return
    previous = booking.state, booking.starts_at
    _transition(booking, State.EXPIRED, now)
    events.emit(booking, "hold_expired", now, previous=previous)


def _finish_request(change, state, now, actor_id=None):
    change.state, change.decided_at, change.decided_by_id = state, now, actor_id
    change.save(update_fields=["state", "decided_at", "decided_by"])


def expire_request(booking, pending, now):
    if pending and pending.deadline <= now:
        _finish_request(pending, ChangeState.EXPIRED, now)
        booking.revision += 1
        booking.save(update_fields=["revision"])
        events.emit(booking, "change_expired", now, change=pending)
        return None
    return pending


@contextmanager
def _preserve_expirations():
    # An invalid command rolls back its writes but commits any authoritative expiry already recorded.
    error = None
    with transaction.atomic():

        def remember(original):
            nonlocal error
            error = original

        yield remember
    if error is not None:
        raise error


def _storage_conflict(error):
    cause = error.__cause__
    if getattr(cause, "sqlstate", None) == "23P01":
        fail("booking_time_unavailable")
    if (
        getattr(getattr(cause, "diag", None), "constraint_name", None)
        == "booking_one_customer_hold"
    ):
        fail("booking_customer_hold_limit")
    raise error


def retry_command(callback):
    for attempt in range(2):
        try:
            return callback()
        except DatabaseError as error:
            code = getattr(error.__cause__, "sqlstate", None)
            if code not in {"40P01", "40001", "55P03"}:
                raise
            if attempt:
                fail("booking_check_unavailable", 503, retry_after=1)


def create_hold(request, tenant_id, profile_id, data, key, *, locale):
    command = ["hold", tenant_id, profile_id, data]
    with _preserve_expirations() as remember:
        scope = lock_scope(tenant_id, profile_id, request.user.pk, request=request)
        response = events.replay(scope.actor.pk, key, command)
        if response:
            booking = Booking.objects.select_for_update().get(pk=response.booking_id)
            expire_hold(booking, now_db())
            return booking, True
        if not hold_creation_enabled():
            fail("booking_hold_unavailable", 503)
        if not scope.customer.is_profile_complete:
            fail("booking_profile_required")
        if scope.customer.pk == scope.provider.pk:
            fail("booking_self_unavailable")
        offerings = calendar.select_offerings(scope.tenant, scope.profile, data["offerings"])
        rows = _lock_bookings(scope)
        now = now_db()
        for row in rows:
            expire_hold(row, now)
        try:
            with transaction.atomic():
                return _admit(
                    scope, offerings, rows, data, key, command, locale, request.correlation_id
                )
        except IntegrityError as error:
            try:
                _storage_conflict(error)
            except TenantError as conflict:
                remember(conflict)
        except TenantError as error:
            remember(error)


def _admit(scope, offerings, rows, data, key, command, locale, correlation):
    now = now_db()
    for row in rows:
        expire_hold(row, now)
    if any(row.state == State.HELD and row.customer_id == scope.customer.pk for row in rows):
        fail("booking_customer_hold_limit")
    if sum(row.state == State.HELD and row.provider_id == scope.provider.pk for row in rows) >= 4:
        fail("booking_provider_hold_limit")
    total = sum(row.price_tomans for row in offerings)
    if total < MIN_TOTAL:
        fail("booking_deposit_policy_unavailable")
    bundle = engine.bundle_for(offerings, scope.policy.appointment_gap_minutes)
    if bundle.preparation + bundle.duration + bundle.trailing > engine.MAX_OCCUPANCY:
        fail("validation_error", 400, fields={"offerings": [{"code": "bundle_too_long"}]})
    start = data["starts_at"]
    calendar.assert_start(scope.profile, scope.policy, bundle, start, now=now)
    occupancy.assert_free(scope.provider.pk, scope.customer.pk, bundle, start, now=now)
    now = now_db()
    calendar.assert_start_time(scope.policy, bundle, start, now=now)
    require_new_booking(scope.tenant.pk, now=now)
    expiry = min(now + HOLD_LIFETIME, start - bundle.preparation)
    if expiry <= now:
        fail("booking_time_unavailable")
    booking = Booking.objects.create(
        tenant=scope.tenant,
        staff_profile=scope.profile,
        provider=scope.provider,
        customer=scope.customer,
        tenant_label=scope.tenant.name,
        provider_label=scope.profile.display_name.strip() or "",
        customer_locale=locale,
        created_at=now,
        original_starts_at=start,
        starts_at=start,
        ends_at=start + bundle.duration,
        hold_expires_at=expiry,
        admission_mode=AdmissionMode.CHECKOUT if checkout_enabled() else AdmissionMode.PREVIEW,
        preparation_minutes=bundle.preparation // engine.MINUTE,
        duration_minutes=bundle.duration // engine.MINUTE,
        trailing_minutes=bundle.trailing // engine.MINUTE,
        gap_minutes=scope.policy.appointment_gap_minutes,
        total_tomans=total,
    )
    items = []
    for position, row in enumerate(offerings, start=1):
        name, description = display_text(row, "en")
        name_fa, description_fa = display_text(row, "fa")
        items.append(
            BookingItem(
                booking=booking,
                tenant=scope.tenant,
                staff_profile=scope.profile,
                offering=row,
                service_id=row.service_id,
                position=position,
                offering_revision=row.revision,
                name=name,
                name_fa=name_fa,
                description=description,
                description_fa=description_fa,
                price_tomans=row.price_tomans,
                duration_minutes=row.duration_minutes,
                buffer_before_minutes=row.buffer_before_minutes,
                buffer_after_minutes=row.buffer_after_minutes,
            )
        )
    BookingItem.objects.bulk_create(items)
    occupancy.sync(booking, create=True)
    events.emit(
        booking,
        "hold_created",
        now,
        actor_id=scope.actor.pk,
        key=key,
        command=command,
        correlation=correlation,
        actor_locale=locale,
    )
    return booking, False


def _snapshot(identifier, actor_id, tenant_id=None, *, platform=False):
    from django.db.models import Q

    rows = Booking.objects.filter(pk=identifier)
    if tenant_id is not None:
        rows = rows.filter(tenant_id=tenant_id)
    elif not platform:
        rows = rows.filter(Q(customer_id=actor_id) | Q(provider_id=actor_id))
    row = rows.values("tenant_id", "staff_profile_id", "customer_id").first()
    if row is None:
        fail("not_found", 404)
    return row


def _authorize_action(scope, booking, action, *, platform=False):
    actor = scope.actor
    if action == "recover":
        independent_owner = (
            scope.owner and public_user(scope.owner) and scope.owner.pk != booking.customer_id
        )
        if public_user(scope.provider) or (
            (platform and independent_owner)
            or (not platform and (not independent_owner or actor.pk != scope.owner.pk))
        ):
            fail("not_found", 404)
    elif actor.pk not in (booking.customer_id, booking.provider_id):
        fail("not_found", 404)
    elif action == "release" and actor.pk != booking.customer_id:
        fail("not_found", 404)


def change_booking(
    request,
    identifier,
    action,
    data,
    revision,
    key,
    *,
    locale,
    change_id=None,
    tenant_id=None,
    platform=False,
):
    snapshot = _snapshot(identifier, request.user.pk, tenant_id, platform=platform)
    command = [action, identifier, change_id, revision, data]
    with _preserve_expirations() as remember:
        scope = lock_scope(
            snapshot["tenant_id"],
            snapshot["staff_profile_id"],
            snapshot["customer_id"],
            request=request,
            platform=platform,
        )
        # Existing accepted offering locks precede Booking locks as in Catalog writes.
        if action in ("request", "decide"):
            candidates = BookingItem.objects.filter(booking_id=identifier).values_list(
                "offering_id", flat=True
            )
            calendar.locked_offerings(scope.tenant.pk, scope.profile.pk, list(candidates))
        rows = _lock_bookings(scope, target=identifier)
        booking = next(row for row in rows if row.pk == identifier)
        _authorize_action(scope, booking, action, platform=platform)
        pending = booking.changes.select_for_update().filter(state=ChangeState.PENDING).first()
        change = (
            booking.changes.select_for_update().filter(pk=change_id).first() if change_id else None
        )
        if change_id and change is None:
            fail("not_found", 404)
        if change and scope.actor.pk != (
            change.counterparty_id if action == "decide" else change.proposer_id
        ):
            fail("not_found", 404)
        now = now_db()
        for row in rows:
            expire_hold(row, now)
        pending = expire_request(booking, pending, now)
        if replay := events.replay(scope.actor.pk, key, command):
            return replay.booking, replay.change, True
        try:
            with transaction.atomic():
                if action == "release" and booking.state == State.EXPIRED:
                    fail("booking_hold_elapsed")
                if change and change.deadline <= now:
                    fail("booking_change_elapsed")
                check_revision(booking, revision)
                event = _apply(
                    scope,
                    booking,
                    pending,
                    change,
                    action,
                    data,
                    key,
                    command,
                    locale,
                    request.correlation_id,
                )
                return booking, event.change, False
        except IntegrityError as error:
            try:
                _storage_conflict(error)
            except TenantError as conflict:
                remember(conflict)
        except TenantError as error:
            remember(error)


def _valid_confirmed(booking, now):
    if booking.state != State.CONFIRMED:
        fail("booking_invalid_state")
    if prep_start(booking) <= now:
        fail("booking_change_closed")


def _move_available(scope, booking, start, now):
    if not calendar.provider_safety(scope.tenant, scope.profile, scope.provider):
        fail("booking_time_unavailable")
    calendar.assert_compatible(booking)
    bundle = calendar.frozen_bundle(booking)
    calendar.assert_start(scope.profile, scope.policy, bundle, start, now=now)
    occupancy.assert_free(
        booking.provider_id, booking.customer_id, bundle, start, now=now, exclude=booking.pk
    )


def _cancel(booking, pending, now):
    if pending:
        _finish_request(pending, ChangeState.SUPERSEDED, now)
    _transition(booking, State.CANCELLED, now)


def _apply(scope, booking, pending, change, action, data, key, command, locale, correlation):
    now = now_db()
    actor_id = scope.actor.pk
    participants = (booking.customer_id, booking.provider_id)
    previous = booking.state, booking.starts_at
    financial, recipients = FinancialAction.NONE, ()
    if action == "release":
        if booking.state != State.HELD or now >= booking.hold_expires_at:
            fail(
                "booking_hold_elapsed"
                if booking.state in (State.HELD, State.EXPIRED)
                else "booking_invalid_state"
            )
        _transition(booking, State.CANCELLED, now)
        kind = "hold_released"
    elif action in ("cancel", "recover"):
        _valid_confirmed(booking, now)
        _cancel(booking, pending, now)
        if action == "cancel" and actor_id == booking.customer_id:
            kind, financial = "customer_cancelled", FinancialAction.ALLOCATE_DEPOSIT
        else:
            kind = "recovery_cancelled" if action == "recover" else "provider_cancelled"
            financial = FinancialAction.RETURN_AND_COMPENSATE
        recipients = participants
    elif action == "request":
        _valid_confirmed(booking, now)
        if pending:
            fail("booking_change_pending")
        recent = booking.changes.filter(
            proposer_id=actor_id,
            created_at__gt=now - REQUEST_LIFETIME,
        ).order_by("created_at")
        oldest = list(recent.values_list("created_at", flat=True)[:3])
        if len(oldest) == 3:
            remaining = oldest[0] + REQUEST_LIFETIME - now
            seconds = remaining // timedelta(seconds=1) + bool(remaining.microseconds)
            fail("booking_change_request_limit", 429, retry_after=seconds)
        start = data.get("proposed_starts_at")
        if start is not None:
            if start == booking.starts_at:
                fail("booking_time_unavailable")
            _move_available(scope, booking, start, now)
        now = now_db()
        _valid_confirmed(booking, now)
        deadline = min(now + REQUEST_LIFETIME, prep_start(booking))
        if start is not None:
            calendar.assert_start_time(
                scope.policy, calendar.frozen_bundle(booking), start, now=now
            )
            deadline = min(deadline, start - engine.MINUTE * booking.preparation_minutes)
        if deadline <= now:
            fail("booking_time_unavailable")
        booking.revision += 1
        booking.save(update_fields=["revision"])
        counterparty = next(user for user in participants if user != actor_id)
        change = BookingChangeRequest.objects.create(
            booking=booking,
            proposer_id=actor_id,
            counterparty_id=counterparty,
            kind=data["type"],
            original_starts_at=booking.starts_at,
            proposed_starts_at=start,
            reason=data.get("reason", ""),
            base_revision=booking.revision,
            created_at=now,
            deadline=deadline,
        )
        kind, recipients = "change_requested", (counterparty,)
    else:
        _valid_confirmed(booking, now)
        if (
            change is None
            or pending is None
            or change.pk != pending.pk
            or change.base_revision != booking.revision
        ):
            fail("booking_invalid_state")
        if change.deadline <= now:
            fail("booking_change_elapsed")
        if action == "withdraw":
            _finish_request(change, ChangeState.WITHDRAWN, now, actor_id)
            kind, recipients = "change_withdrawn", (change.counterparty_id,)
        elif data["decision"] == "REJECT":
            _finish_request(change, ChangeState.REJECTED, now, actor_id)
            kind, recipients = "change_rejected", (change.proposer_id,)
        elif change.kind == ChangeType.CANCEL:
            _finish_request(change, ChangeState.ACCEPTED, now, actor_id)
            _cancel(booking, None, now)
            kind, financial, recipients = (
                "mutually_cancelled",
                FinancialAction.RETURN_DEPOSIT,
                participants,
            )
        else:
            start = change.proposed_starts_at
            _move_available(scope, booking, start, now)
            now = now_db()
            _valid_confirmed(booking, now)
            if change.deadline <= now:
                fail("booking_change_elapsed")
            calendar.assert_start_time(
                scope.policy, calendar.frozen_bundle(booking), start, now=now
            )
            _finish_request(change, ChangeState.ACCEPTED, now, actor_id)
            booking.starts_at = start
            booking.ends_at = start + engine.MINUTE * booking.duration_minutes
            booking.revision += 1
            booking.save(update_fields=["starts_at", "ends_at", "revision"])
            occupancy.sync(booking)
            kind, recipients = "rescheduled", participants
        if kind in ("change_rejected", "change_withdrawn"):
            booking.revision += 1
            booking.save(update_fields=["revision"])
    event = events.emit(
        booking,
        kind,
        now,
        actor_id=actor_id,
        previous=previous,
        change=change,
        key=key,
        command=command,
        correlation=correlation,
        financial=financial,
        recipients=recipients,
        actor_locale=locale,
    )

    if booking.admission_mode == AdmissionMode.CHECKOUT and kind in {
        "rescheduled",
        "customer_cancelled",
        "provider_cancelled",
        "recovery_cancelled",
        "mutually_cancelled",
    }:
        from apps.wallets.services import apply_booking_event

        apply_booking_event(event.pk)
    return event
