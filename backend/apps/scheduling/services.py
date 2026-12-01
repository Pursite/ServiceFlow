from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from psycopg.types.range import Range

from apps.tenants import services as tenants

from . import booking_boundary, engine, selectors
from .models import (
    MAX_BLOCK_DAYS,
    MAX_BLOCKS,
    MAX_CALENDAR_DAYS,
    MAX_HORIZON,
    DateOverrideInterval,
    SchedulingPolicy,
    TimeBlock,
    WeeklyInterval,
    WindowMode,
)

CALENDAR_EVENT = "scheduling_configuration_changed"


def invalid(field, code="invalid"):
    tenants.fail("validation_error", 400, fields={field: [{"code": code}]})


def _update_policy(policy, data, now):
    if data["mode"] == WindowMode.FIXED:
        today = engine.local_date(now)
        start, end = data["fixed_start_date"], data["fixed_end_date"]
        same_start = policy.mode == WindowMode.FIXED and policy.fixed_start_date == start
        same_end = policy.mode == WindowMode.FIXED and policy.fixed_end_date == end
        if not same_start and start < today:
            invalid("fixed_start_date", "invalid_booking_window")
        if not (same_start and same_end) and (
            not today <= end <= today + timedelta(days=MAX_HORIZON)
            or engine.midnight(end + engine.DAY)
            <= now + engine.MINUTE * data["minimum_notice_minutes"]
        ):
            invalid("fixed_end_date", "invalid_booking_window")
    if all(getattr(policy, field) == value for field, value in data.items()):
        return False
    for field, value in data.items():
        setattr(policy, field, value)
    return True


def _protect(tenant, policy, change, now):
    booking_boundary.protect_capacity(
        tenant.pk,
        policy.pk,
        before=lambda first, last: selectors.read_calendar(policy.pk, first, last),
        after=lambda first, last: selectors.read_calendar(policy.pk, first, last, change),
        as_of=now,
    )


def _replace_week(tenant, policy, changes, now):
    rows = selectors.weekly_rows(policy.pk)
    old = [(row.weekday, row.kind, row.minutes.lower, row.minutes.upper) for row in rows]
    if old == changes:
        return None
    _protect(tenant, policy, selectors.CalendarChange(weekly=changes), now)

    def persist():
        rows.delete()
        WeeklyInterval.objects.bulk_create(
            [
                WeeklyInterval(policy=policy, weekday=day, kind=kind, minutes=Range(start, end))
                for day, kind, start, end in changes
            ]
        )

    return persist


def _replace_date(tenant, policy, day, changes, now):
    today = engine.local_date(now)
    if not today <= day <= today + timedelta(days=MAX_CALENDAR_DAYS):
        invalid("date", "schedule_date_out_of_range")
    rows = selectors.override_rows(policy.pk, day, day + engine.DAY)
    if [(row.minutes.lower, row.minutes.upper) for row in rows] == changes:
        return None
    _protect(tenant, policy, selectors.CalendarChange(date=day, day_intervals=tuple(changes)), now)

    def persist():
        rows.delete()
        DateOverrideInterval.objects.bulk_create(
            [
                DateOverrideInterval(policy=policy, date=day, minutes=Range(start, end))
                for start, end in changes
            ]
        )

    return persist


def _edit_block(tenant, policy, key, span, now):
    old = TimeBlock.objects.filter(policy_id=policy.pk, key=key).first()
    if old and old.timespan.upper <= now:
        tenants.fail("schedule_block_elapsed")
    if old is None and span is None:
        return None, False
    if span:
        start, end = span
        today = engine.local_date(now)
        latest = engine.midnight(today + timedelta(days=MAX_CALENDAR_DAYS + 1))
        same_start = old is not None and old.timespan.lower == start
        if not (
            start < end <= latest and now < end and (same_start or engine.midnight(today) <= start)
        ):
            invalid("ends_at", "schedule_date_out_of_range")
        if end - start > timedelta(days=MAX_BLOCK_DAYS):
            invalid("ends_at", "schedule_block_too_long")
        if old and (old.timespan.lower, old.timespan.upper) == span:
            return None, False
        if old is None and selectors.block_rows(policy.pk, now, latest).count() >= MAX_BLOCKS:
            invalid("ends_at", "schedule_block_limit")
    _protect(tenant, policy, selectors.CalendarChange(block_key=key, block=span), now)

    def persist():
        if span is None:
            old.delete()
        else:
            row = old or TimeBlock(policy=policy, key=key)
            row.timespan = Range(*span)
            row.save()

    return persist, old is None


def update(request, tenant_id, revision, section, data, *, key=None):
    with tenants.authorized(request, tenant_id, tenants.ALL_ROLES) as (tenant, member, actor):
        profile = selectors.locked_profile(member)
        policy = SchedulingPolicy.objects.select_for_update().filter(pk=profile.pk).first()
        if policy is None:
            policy = SchedulingPolicy(staff_profile=profile, revision=0)
        tenants.check_revision(policy, revision)
        now = timezone.now()
        persist, created = None, False
        if section == "policy":
            changed = _update_policy(policy, data, now)
        else:
            if section == "weekly":
                persist = _replace_week(tenant, policy, data, now)
            elif section == "overrides":
                persist = _replace_date(tenant, policy, key, data, now)
            elif section == "blocks":
                persist, created = _edit_block(tenant, policy, key, data, now)
            else:
                raise ValueError("Unknown Scheduling section.")
            changed = persist is not None
        if changed:
            previous = policy.revision
            policy.revision += 1
            try:
                with transaction.atomic():
                    policy.save()
                    if persist:
                        persist()
            except IntegrityError as error:
                if getattr(error.__cause__, "sqlstate", None) == "23P01":
                    tenants.fail("schedule_interval_conflict")
                raise
            tenants.audit(
                tenant,
                actor,
                CALENDAR_EVENT,
                target=profile.pk,
                section=section,
                previous_revision=previous,
                revision=policy.revision,
            )
        return policy, created
