from datetime import timedelta

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, IntegerRangeField, RangeOperators
from django.contrib.postgres.fields.ranges import RangeEndsWith, RangeStartsWith
from django.db import models
from django.db.models import Case, F, Func, Q, Value, When
from django.db.models.lookups import LessThanOrEqual

MINUTES_PER_DAY = 1440
MAX_NOTICE = 7 * MINUTES_PER_DAY
MAX_HORIZON = 90
MAX_GAP = 180
SLOT_INCREMENTS = (5, 10, 15, 30)
MAX_DAILY_INTERVALS = 8
MAX_CALENDAR_DAYS = 365
MAX_BLOCKS = 128
MAX_BLOCK_DAYS = 90


class WindowMode(models.TextChoices):
    ROLLING = "ROLLING", "Rolling"
    FIXED = "FIXED", "Fixed"


class IntervalKind(models.TextChoices):
    WORK = "WORK", "Work"
    BREAK = "BREAK", "Break"


class SchedulingPolicy(models.Model):
    staff_profile = models.OneToOneField(
        "tenants.StaffProfile",
        on_delete=models.PROTECT,
        primary_key=True,
    )
    mode = models.CharField(max_length=7, choices=WindowMode, default=WindowMode.ROLLING)
    minimum_notice_minutes = models.PositiveSmallIntegerField(default=0)
    rolling_days = models.PositiveSmallIntegerField(null=True, default=14)
    fixed_start_date = models.DateField(null=True, default=None)
    fixed_end_date = models.DateField(null=True, default=None)
    slot_increment_minutes = models.PositiveSmallIntegerField(default=15)
    appointment_gap_minutes = models.PositiveSmallIntegerField(default=0)
    revision = models.PositiveBigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="scheduling_policy_window_ck",
                condition=Q(
                    mode=WindowMode.ROLLING,
                    rolling_days__isnull=False,
                    rolling_days__range=(1, MAX_HORIZON),
                    minimum_notice_minutes__lt=F("rolling_days") * MINUTES_PER_DAY,
                    fixed_start_date__isnull=True,
                    fixed_end_date__isnull=True,
                )
                | Q(
                    mode=WindowMode.FIXED,
                    rolling_days__isnull=True,
                    fixed_start_date__isnull=False,
                    fixed_end_date__isnull=False,
                    fixed_end_date__gte=F("fixed_start_date"),
                ),
            ),
            models.CheckConstraint(
                name="scheduling_policy_limits_ck",
                condition=Q(
                    minimum_notice_minutes__range=(0, MAX_NOTICE),
                    appointment_gap_minutes__range=(0, MAX_GAP),
                    slot_increment_minutes__in=SLOT_INCREMENTS,
                    revision__gte=1,
                ),
            ),
        ]


def minute_range_bounds():
    return Q(
        minutes__isempty=False,
        minutes__lower_inf=False,
        minutes__upper_inf=False,
        minutes__startswith__gte=0,
        minutes__endswith__lte=MINUTES_PER_DAY,
    )


def exclude_overlap(name, range_field, *scope):
    return ExclusionConstraint(
        name=name,
        expressions=[
            *((field, RangeOperators.EQUAL) for field in scope),
            (range_field, RangeOperators.OVERLAPS),
        ],
    )


class WeeklyInterval(models.Model):
    policy = models.ForeignKey(SchedulingPolicy, on_delete=models.PROTECT)
    weekday = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=5, choices=IntervalKind)
    minutes = IntegerRangeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="scheduling_weekly_bounds_ck",
                condition=minute_range_bounds()
                & Q(weekday__range=(0, 6), kind__in=IntervalKind.values),
            ),
            exclude_overlap(
                "scheduling_weekly_overlap_excl", "minutes", "policy", "weekday", "kind"
            ),
        ]


class DateOverrideInterval(models.Model):
    policy = models.ForeignKey(SchedulingPolicy, on_delete=models.PROTECT, db_index=False)
    date = models.DateField()
    minutes = IntegerRangeField()

    class Meta:
        indexes = [models.Index(fields=["policy", "date"], name="scheduling_override_date_idx")]
        constraints = [
            models.CheckConstraint(
                name="scheduling_override_bounds_ck", condition=minute_range_bounds()
            ),
            exclude_overlap("scheduling_override_overlap_excl", "minutes", "policy", "date"),
        ]


def finite_block_bounds():
    start = RangeStartsWith(F("timespan"))
    end = RangeEndsWith(F("timespan"))
    valid = Q(
        Func(start, function="isfinite", output_field=models.BooleanField()),
        Func(end, function="isfinite", output_field=models.BooleanField()),
        timespan__isempty=False,
        timespan__lower_inf=False,
        timespan__upper_inf=False,
        timespan__lower_inc=True,
        timespan__upper_inc=False,
    )
    # Subtracting explicit timestamp infinities raises an error in PostgreSQL.
    duration = Case(When(valid, then=end - start), output_field=models.DurationField())
    return valid & Q(LessThanOrEqual(duration, Value(timedelta(days=MAX_BLOCK_DAYS))))


class TimeBlock(models.Model):
    policy = models.ForeignKey(SchedulingPolicy, on_delete=models.PROTECT, db_index=False)
    key = models.UUIDField()
    timespan = DateTimeRangeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["policy", "key"], name="scheduling_block_key_uq"),
            models.CheckConstraint(
                name="scheduling_block_bounds_ck",
                condition=finite_block_bounds(),
            ),
            exclude_overlap("scheduling_block_overlap_excl", "timespan", "policy"),
        ]
