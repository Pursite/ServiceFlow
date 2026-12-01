from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from apps.scheduling import engine, serializers
from apps.scheduling.models import IntervalKind, SchedulingPolicy

FIRST = date(2026, 12, 1)


def instant(day, hour=0, minute=0):
    return engine.midnight(day) + timedelta(hours=hour, minutes=minute)


def offering(duration, before=0, after=0):
    return SimpleNamespace(
        duration_minutes=duration,
        buffer_before_minutes=before,
        buffer_after_minutes=after,
    )


def test_rolling_window_moves_both_boundaries_and_accepts_zero_notice():
    now = instant(FIRST, 10)
    policy = SchedulingPolicy(minimum_notice_minutes=1440)
    assert engine.booking_window(policy, now) == (now + engine.DAY, now + 14 * engine.DAY)
    assert engine.booking_window(policy, now + engine.DAY) == (
        now + 2 * engine.DAY,
        now + 15 * engine.DAY,
    )
    policy.minimum_notice_minutes = 0
    assert engine.booking_window(policy, now)[0] == now


def test_fixed_window_stays_put_with_inclusive_dates_and_exclusive_cutoff():
    policy = SchedulingPolicy(
        mode="FIXED",
        rolling_days=None,
        fixed_start_date=FIRST + engine.DAY,
        fixed_end_date=FIRST + 14 * engine.DAY,
        minimum_notice_minutes=1440,
    )
    first_now = instant(FIRST, 10)
    cutoff = instant(FIRST + 15 * engine.DAY)
    assert engine.booking_window(policy, first_now) == (first_now + engine.DAY, cutoff)
    assert engine.booking_window(policy, first_now + engine.DAY) == (
        first_now + 2 * engine.DAY,
        cutoff,
    )
    assert (
        engine.starts_for(
            policy, engine.bundle_for([offering(15)], 0), cutoff, FIRST, FIRST + 16 * engine.DAY, []
        )
        == []
    )


@pytest.mark.parametrize("step", [5, 10, 15, 30])
def test_grid_notice_and_exact_free_boundaries(step):
    policy = SchedulingPolicy(slot_increment_minutes=step)
    now = instant(FIRST, 9)
    bundle = engine.bundle_for([offering(10, before=5, after=5)], 0)
    free = [(now, now + timedelta(hours=1))]
    actual = engine.starts_for(policy, bundle, now, FIRST, FIRST + engine.DAY, free)
    assert actual == [now + timedelta(minutes=minute) for minute in range(step, 46, step)]


def test_cutoff_applies_to_start_and_full_occupancy_can_cross_midnight():
    policy = SchedulingPolicy(
        mode="FIXED", rolling_days=None, fixed_start_date=FIRST, fixed_end_date=FIRST
    )
    next_day = FIRST + engine.DAY
    now = instant(FIRST, 23)
    bundle = engine.bundle_for([offering(30, before=5, after=5)], 0)
    weekly = {
        FIRST.weekday(): [(IntervalKind.WORK, (23 * 60, 1440))],
        next_day.weekday(): [(IntervalKind.WORK, (0, 60))],
    }
    free = engine.calendar_intervals(weekly, {}, [], FIRST, next_day)
    assert free == [(now, instant(next_day, 1))]
    assert engine.starts_for(policy, bundle, now, FIRST, next_day + engine.DAY, free)[
        -1
    ] == instant(FIRST, 23, 45)


def test_overrides_replace_regular_break_and_absolute_blocks_always_win():
    weekly = {FIRST.weekday(): [("WORK", (540, 720)), ("WORK", (900, 1080)), ("BREAK", (600, 630))]}
    blocks = [(instant(FIRST, 10, 30), instant(FIRST, 11))]
    regular = engine.calendar_intervals(weekly, {}, blocks, FIRST, FIRST)
    assert regular == [
        (instant(FIRST, 9), instant(FIRST, 10)),
        (instant(FIRST, 11), instant(FIRST, 12)),
        (instant(FIRST, 15), instant(FIRST, 18)),
    ]
    override = engine.calendar_intervals(
        weekly, {FIRST: [(600, 660), (720, 780)]}, blocks, FIRST, FIRST
    )
    assert override == [
        (instant(FIRST, 10), instant(FIRST, 10, 30)),
        (instant(FIRST, 12), instant(FIRST, 13)),
    ]
    assert (
        engine.calendar_intervals(
            weekly, {}, [(instant(FIRST), instant(FIRST + engine.DAY))], FIRST, FIRST
        )
        == []
    )


def test_bundle_bridges_with_maximum_and_keeps_appointment_gap_at_end():
    now = instant(FIRST, 10)
    bundle = engine.bundle_for([offering(30, 5, 10), offering(20, 15, 5)], 10)
    assert bundle.duration == timedelta(minutes=65)
    assert bundle.occupied_at(now) == (instant(FIRST, 9, 55), instant(FIRST, 11, 15))
    assert engine.bundle_for([offering(30, 5, 5)], 0).occupied_at(now) == (
        instant(FIRST, 9, 55),
        instant(FIRST, 10, 35),
    )
    assert engine.bundle_for([offering(30, 5, 5)], 10).occupied_at(now) == (
        instant(FIRST, 9, 55),
        instant(FIRST, 10, 40),
    )


def test_sweep_removes_ranges_spanning_multiple_work_intervals():
    assert engine.subtract([(0, 4), (5, 10), (12, 15)], [(2, 8), (9, 12)]) == [
        (0, 2),
        (8, 9),
        (12, 15),
    ]


def test_timezone_gap_fold_and_year_boundary():
    zone = ZoneInfo("America/New_York")
    skipped = datetime(2026, 3, 8, 2, 30)
    repeated = datetime(2026, 11, 1, 1, 30)
    assert engine.wall_instants(skipped, zone) == []
    assert engine.boundary(skipped, zone=zone) == datetime(2026, 3, 8, 7, tzinfo=UTC)
    assert engine.wall_instants(repeated, zone) == [
        datetime(2026, 11, 1, h, 30, tzinfo=UTC) for h in (5, 6)
    ]
    assert engine.boundary(repeated, later=True, zone=zone) == datetime(
        2026, 11, 1, 6, 30, tzinfo=UTC
    )
    assert engine.local_date(datetime(2026, 12, 31, 21, tzinfo=UTC)) == date(2027, 1, 1)


@pytest.mark.parametrize(
    ("intervals", "valid"),
    [
        ([{"start": "23:50", "end": "24:00"}], True),
        ([{"start": "24:00", "end": "24:00"}], False),
        ([{"start": "16:00", "end": "16:00"}], False),
        ([{"start": "09:00", "end": "10:00"}, {"start": "10:00", "end": "11:00"}], True),
        ([{"start": "09:00", "end": "10:00"}, {"start": "09:59", "end": "11:00"}], False),
    ],
)
def test_date_override_interval_validation(intervals, valid):
    serializer = serializers.OverrideInput(data={"intervals": intervals})
    assert serializer.is_valid() is valid


def test_weekly_break_must_fit_work_union():
    request = serializers.WeeklyInput(
        data={
            "intervals": [
                {"weekday": 0, "kind": "WORK", "start": "09:00", "end": "12:00"},
                {"weekday": 0, "kind": "BREAK", "start": "11:50", "end": "12:10"},
            ]
        }
    )
    assert not request.is_valid()
    assert request.errors["intervals"][0].code == "break_outside_work"
