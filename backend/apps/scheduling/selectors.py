from collections import defaultdict
from dataclasses import dataclass
from datetime import date as LocalDate
from datetime import datetime
from uuid import UUID

from psycopg.types.range import Range

from apps.catalog.tenant_selectors import public_offerings
from apps.tenants.models import StaffProfile, TenantStatus
from apps.tenants.services import fail, workspace
from apps.wallets.eligibility import require_new_booking

from . import booking_boundary, engine
from .models import DateOverrideInterval, SchedulingPolicy, TimeBlock, WeeklyInterval


@dataclass(frozen=True)
class CalendarChange:
    weekly: list | None = None
    date: LocalDate | None = None
    day_intervals: tuple = ()
    block_key: UUID | None = None
    block: tuple[datetime, datetime] | None = None


def current_policy(profile_id):
    return SchedulingPolicy.objects.filter(pk=profile_id).first() or SchedulingPolicy(
        staff_profile_id=profile_id,
        revision=0,
    )


def owned_profile_id(request, tenant_id):
    tenant, member = workspace(request, tenant_id, restricted=True)
    if tenant.status in (TenantStatus.ARCHIVED, TenantStatus.SUSPENDED):
        fail("invalid_transition")
    return member.pk


def stable_read(profile_id, read):
    for _ in range(2):
        policy = current_policy(profile_id)
        result = read(policy) if policy.revision else read(None)
        if policy.revision == current_policy(profile_id).revision:
            return policy, result
    fail("schedule_read_unavailable", 503, retry_after=1)


def weekly_rows(profile_id):
    return WeeklyInterval.objects.filter(policy_id=profile_id).order_by(
        "weekday", "kind", "minutes"
    )


def override_rows(profile_id, first, stop):
    return DateOverrideInterval.objects.filter(
        policy_id=profile_id,
        date__gte=first,
        date__lt=stop,
    ).order_by("date", "minutes")


def block_rows(profile_id, start, end):
    return TimeBlock.objects.filter(
        policy_id=profile_id,
        timespan__overlap=Range(start, end),
    ).order_by("timespan")


def read_calendar(profile_id, first, last, change=None):
    weekly = defaultdict(list)
    overrides = defaultdict(list)
    if change and change.weekly is not None:
        weekly_values = change.weekly
    else:
        weekly_values = [
            (row.weekday, row.kind, row.minutes.lower, row.minutes.upper)
            for row in weekly_rows(profile_id)
        ]
    for day, kind, start, end in weekly_values:
        weekly[day].append((kind, (start, end)))
    for row in override_rows(profile_id, first, last + engine.DAY):
        overrides[row.date].append((row.minutes.lower, row.minutes.upper))
    if change and change.date is not None:
        overrides.pop(change.date, None)
        if change.day_intervals:
            overrides[change.date] = change.day_intervals
    blocks = [
        (row.timespan.lower, row.timespan.upper)
        for row in block_rows(
            profile_id, engine.midnight(first), engine.midnight(last + engine.DAY)
        )
        if not change or row.key != change.block_key
    ]
    if change and change.block:
        blocks.append(change.block)
    return engine.calendar_intervals(weekly, overrides, blocks, first, last)


def availability(tenant_id, profile_id, data, now, *, customer_id=None):
    selected = data["offerings"]
    rows = {
        row.pk: row
        for row in public_offerings(tenant_id, profile_id)
        .filter(pk__in=[item["id"] for item in selected])
        .select_related("staff_profile__membership")
    }
    if len(rows) != len(selected):
        fail("not_found", 404)
    if any(str(rows[item["id"]].revision) != item["configuration_revision"] for item in selected):
        fail("offering_terms_changed")
    require_new_booking(tenant_id)
    offerings = [rows[item["id"]] for item in selected]
    provider_user_id = offerings[0].staff_profile.membership.user_id
    first, stop = data["from"], data["to"]

    def evaluate(policy):
        bundle = engine.bundle_for(offerings, policy.appointment_gap_minutes)
        if bundle.preparation + bundle.duration + bundle.trailing > engine.MAX_OCCUPANCY:
            fail("validation_error", 400, fields={"offerings": [{"code": "bundle_too_long"}]})
        span_start = max(now, engine.midnight(first) - bundle.preparation)
        span_end = engine.midnight(stop) + bundle.duration + bundle.trailing
        work = []
        if policy.revision:
            work = read_calendar(
                profile_id, engine.local_date(span_start), engine.local_date(span_end)
            )
        starts = (
            []
            if provider_user_id == customer_id
            else engine.starts_for(policy, bundle, now, first, stop, work)
        )
        slots = booking_boundary.classify_starts(
            provider_user_id,
            tenant_id,
            profile_id,
            customer_id,
            starts,
            bundle,
            span=(span_start, span_end),
            as_of=now,
        )
        return {
            "timezone": engine.TEHRAN.key,
            "evaluated_at": now,
            "customer_duration_minutes": bundle.duration // engine.MINUTE,
            "starts_at": [slot["starts_at"] for slot in slots if slot["state"] == "AVAILABLE"],
            "slots": slots,
        }

    _, result = stable_read(
        profile_id, lambda policy: evaluate(policy or SchedulingPolicy(revision=0))
    )
    return result


def locked_profile(member):
    return StaffProfile.objects.select_for_update().get(membership=member)
