"""Pure, bounded calendar and appointment interval operations."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from apps.locations.selectors import IRAN_TIMEZONE

from .models import MINUTES_PER_DAY, IntervalKind, WindowMode

TEHRAN = ZoneInfo(IRAN_TIMEZONE)
DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
MAX_OCCUPANCY = timedelta(days=1)


@dataclass(frozen=True)
class Bundle:
    preparation: timedelta
    duration: timedelta
    trailing: timedelta

    def occupied_at(self, start):
        return start - self.preparation, start + self.duration + self.trailing


def bundle_for(offerings, gap):
    transition = sum(
        max(previous.buffer_after_minutes, following.buffer_before_minutes)
        for previous, following in pairwise(offerings)
    )
    return Bundle(
        MINUTE * offerings[0].buffer_before_minutes,
        MINUTE * (sum(row.duration_minutes for row in offerings) + transition),
        MINUTE * max(offerings[-1].buffer_after_minutes, gap),
    )


def wall_instants(wall, zone=TEHRAN):
    options = {wall.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)}
    return sorted(
        instant for instant in options if instant.astimezone(zone).replace(tzinfo=None) == wall
    )


def boundary(wall, *, later=False, zone=TEHRAN):
    instants = wall_instants(wall, zone)
    if not instants:
        # Offset jumps can omit part or all of a wall date. Search only invalid boundaries.
        minute = wall.replace(second=0, microsecond=0)
        for _ in range(MINUTES_PER_DAY):
            minute += MINUTE
            instants = wall_instants(minute, zone)
            if instants:
                break
        else:
            raise ValueError("Unable to resolve a local time boundary.")
    return instants[-1 if later else 0]


def midnight(day):
    return boundary(datetime.combine(day, time.min))


def local_date(instant):
    return instant.astimezone(TEHRAN).date()


def booking_window(policy, now):
    earliest = now + MINUTE * policy.minimum_notice_minutes
    if policy.mode == WindowMode.FIXED:
        return max(earliest, midnight(policy.fixed_start_date)), midnight(
            policy.fixed_end_date + DAY
        )
    wall = now.astimezone(TEHRAN).replace(tzinfo=None)
    return earliest, boundary(wall + DAY * policy.rolling_days)


def merge(intervals):
    merged = []
    for start, end in sorted(intervals):
        if start >= end:
            continue
        if merged and merged[-1][1] >= start:
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
        else:
            merged.append((start, end))
    return merged


def subtract(positive, negative):
    """Subtract normalized intervals using a single sweep."""
    result = []
    blocked = iter(negative)
    block = next(blocked, None)
    for start, end in positive:
        while block and block[0] < end:
            if start < block[0]:
                result.append((start, block[0]))
            start = max(start, block[1])
            if block[1] > end:
                break
            block = next(blocked, None)
        if start < end:
            result.append((start, end))
    return result


def local_interval(day, minutes, *, blocked=False):
    wall = datetime.combine(day, time.min)
    start, end = minutes
    return boundary(wall + MINUTE * start, later=not blocked), boundary(
        wall + MINUTE * end, later=blocked
    )


def calendar_intervals(weekly, overrides, blocks, first, last):
    working = []
    unavailable = list(blocks)
    for offset in range((last - first).days + 1):
        day = first + DAY * offset
        if day in overrides:
            working.extend(local_interval(day, span) for span in overrides[day])
            continue
        for kind, span in weekly.get(day.weekday(), ()):
            if kind == IntervalKind.WORK:
                working.append(local_interval(day, span))
            else:
                unavailable.append(local_interval(day, span, blocked=True))
    return subtract(merge(working), merge(unavailable))


def starts_for(policy, bundle, now, first, stop, free):
    lower, upper = booking_window(policy, now)
    lower = max(lower, now + bundle.preparation, midnight(first))
    upper = min(upper, midnight(stop))
    if lower >= upper or not free:
        return []
    candidates = []
    for offset in range((stop - first).days):
        wall = datetime.combine(first + offset * DAY, time.min)
        for minute in range(0, MINUTES_PER_DAY, policy.slot_increment_minutes):
            candidates.extend(
                instant
                for instant in wall_instants(wall + minute * MINUTE)
                if lower <= instant < upper
            )
    intervals = iter(free)
    interval = next(intervals, None)
    valid = []
    for start in sorted(candidates):
        occupied_start, occupied_end = bundle.occupied_at(start)
        while interval and interval[1] <= occupied_start:
            interval = next(intervals, None)
        if interval is None:
            break
        if interval[0] <= occupied_start and occupied_end <= interval[1]:
            valid.append(start)
    return valid
