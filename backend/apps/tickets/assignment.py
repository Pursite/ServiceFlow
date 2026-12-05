"""Assignment is serialized separately from ticket intake and conversation."""

import logging
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.db import DatabaseError, connection, transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.views.decorators.debug import sensitive_variables

from apps.accounts import owner_auth
from apps.accounts.models import PlatformSupportGrant, SupportGrantStatus, User
from apps.accounts.services.errors import AccountError
from apps.accounts.support import eligible

from .models import AuthorRole, Status, Ticket, TicketAssignmentEvent
from .policy import now_db
from .selectors import active_tickets, effective_status

LOG = logging.getLogger(__name__)
LOCK_ID = 0x53465449434B4554


def _try_lock():
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '1s'")
        cursor.execute("SET LOCAL statement_timeout = '2s'")
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [LOCK_ID])
        return cursor.fetchone()[0]


def eligible_accounts():
    return User.objects.filter(
        is_active=True,
        retired_at__isnull=True,
        is_staff=False,
        is_superuser=False,
        email__isnull=False,
        email_verified_at__isnull=False,
        email_confirmation_expires_at__isnull=True,
    ).exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX)


def eligible_grants():
    return PlatformSupportGrant.objects.filter(
        status=SupportGrantStatus.ACTIVE,
        user_id__in=eligible_accounts().values("pk"),
    )


def accepting_grants():
    return eligible_grants().exclude(assignment_preference__accepting_tickets=False)


def workload(grants, now):
    counts = (
        active_tickets(Ticket.objects.all(), now)
        .filter(assigned_grant_id=OuterRef("pk"), assigned_grant_revision=OuterRef("revision"))
        .order_by()
        .values("assigned_grant_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return grants.annotate(active_workload=Coalesce(Subquery(counts), Value(0)))


def _candidate(ticket, now):
    last = (
        TicketAssignmentEvent.objects.filter(next_grant_id=OuterRef("pk"))
        .order_by("-occurred_at", "-id")
        .values("occurred_at")[:1]
    )
    return (
        workload(accepting_grants().exclude(pk=ticket.submitted_by_id), now)
        .annotate(last_assignment=Subquery(last))
        .order_by("active_workload", F("last_assignment").asc(nulls_first=True), "pk")
        .values_list("pk", flat=True)
        .first()
    )


def _grant(locked_user):
    if not eligible(locked_user):
        return None
    grant = (
        PlatformSupportGrant.objects.select_for_update()
        .filter(pk=locked_user.pk, status=SupportGrantStatus.ACTIVE)
        .first()
    )
    if grant and not accepting_grants().filter(pk=grant.pk).exists():
        return None
    return grant


def valid_assignments(rows):
    current = eligible_grants().filter(
        pk=OuterRef("assigned_grant_id"), revision=OuterRef("assigned_grant_revision")
    )
    return rows.annotate(valid_assignment=Exists(current))


def _needs_assignment(now):
    return valid_assignments(active_tickets(Ticket.objects.all(), now)).filter(
        valid_assignment=False
    )


def _pending_with_candidates(now):
    candidates = accepting_grants().exclude(pk=OuterRef("submitted_by_id"))
    return _needs_assignment(now).annotate(has_candidate=Exists(candidates))


ACTIONABLE = Q(assigned_grant__isnull=False) | Q(has_candidate=True)


def assignment_backlog(now):
    enabled = settings.PLATFORM_SUPPORT_ENABLED
    counts = _pending_with_candidates(now).aggregate(
        unassigned_tickets=Count("pk", filter=Q(assigned_grant__isnull=True)),
        invalid_assignments=Count("pk", filter=Q(assigned_grant__isnull=False)),
        assignment_candidates=Count("pk", filter=Q(has_candidate=True)),
        assignment_waiting=Count("pk", filter=Q(assigned_grant__isnull=True, has_candidate=False)),
        actionable_assignments=Count("pk", filter=ACTIONABLE),
    )
    if not enabled:
        counts["actionable_assignments"] = 0
    return {"assignment_enabled": enabled, **counts}


def _next(now):
    return _pending_with_candidates(now).filter(ACTIONABLE).order_by("created_at", "pk").first()


def _record(ticket, grant, now, actor=None, key=None, correlation_id=None):
    old_id = ticket.assigned_grant_id
    event = TicketAssignmentEvent.objects.create(
        ticket=ticket,
        revision=ticket.assignment_revision + 1,
        previous_grant_id=old_id,
        previous_grant_revision=ticket.assigned_grant_revision,
        next_grant=grant,
        next_grant_revision=grant.revision if grant else None,
        actor=actor,
        request_key=key,
        occurred_at=now,
        correlation_id=correlation_id or uuid4(),
    )
    ticket.assigned_grant = grant
    ticket.assigned_grant_revision = event.next_grant_revision
    ticket.assignment_revision = event.revision
    ticket.save(update_fields=["assigned_grant", "assigned_grant_revision", "assignment_revision"])
    if old_id is not None:
        ticket.read_states.filter(audience=AuthorRole.SUPPORT).delete()
    return event


@transaction.atomic
def assign_next(identifier=None):
    if not settings.PLATFORM_SUPPORT_ENABLED or not _try_lock():
        return False
    now = now_db()
    ticket = (
        _needs_assignment(now).filter(pk=identifier).first()
        if identifier is not None
        else _next(now)
    )
    if ticket is None:
        return False
    candidate = _candidate(ticket, now)
    grant = None
    if candidate is not None:
        locked_user = User.objects.select_for_update().filter(pk=candidate).first()
        grant = _grant(locked_user)
        if grant is None:
            return False
    locked_ticket = Ticket.objects.select_for_update(skip_locked=True).filter(pk=ticket.pk).first()
    if locked_ticket is None:
        return False
    now = now_db()
    if not _needs_assignment(now).filter(pk=locked_ticket.pk).exists():
        return False
    if grant is None and locked_ticket.assigned_grant_id is None:
        return False
    _record(locked_ticket, grant, now)
    return True


def try_assignment(identifier=None):
    try:
        return assign_next(identifier)
    except DatabaseError:
        # Keep intake successful and avoid logging the database error's row detail.
        LOG.warning("Ticket assignment deferred after a database error.")
        return False
    except Exception:
        LOG.error("Ticket assignment deferred after an unexpected error.")
        return False


@sensitive_variables()
@transaction.atomic
def reassign(request, identifier, target_id, expected, key, credentials, correlation_id):
    if not settings.PLATFORM_SUPPORT_ENABLED:
        raise AccountError("forbidden", 403)
    if not _try_lock():
        raise AccountError("security_unavailable", 503)
    owner_id = settings.SITE_OWNER_USER_ID
    accounts = {
        row.pk: row
        for row in User.objects.select_for_update()
        .filter(pk__in=[owner_id, target_id])
        .order_by("pk")
    }
    owner = accounts.get(owner_id)
    owner_auth.require_session(request, owner=owner, lock=True)
    grant = _grant(accounts.get(target_id))
    ticket = get_object_or_404(Ticket.objects.select_for_update(), pk=identifier)
    prior = ticket.assignment_events.filter(actor_id=owner_id, request_key=key).first()
    if prior is not None:
        if prior.revision != expected + 1 or prior.next_grant_id != target_id:
            raise AccountError("idempotency_conflict", 409)
        return prior
    now = now_db()
    if ticket.assignment_revision != expected:
        raise AccountError("ticket_stale_assignment", 412)
    if effective_status(ticket.status, ticket.auto_close_at, now) == Status.CLOSED:
        raise AccountError("ticket_closed", 409)
    if grant is None or target_id in (ticket.submitted_by_id, ticket.assigned_grant_id):
        raise AccountError("invalid_transition", 409)
    owner_auth.fresh(request, owner, credentials)
    return _record(ticket, grant, now_db(), owner, key, correlation_id)
