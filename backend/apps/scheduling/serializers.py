import re
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, date
from itertools import pairwise

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers as s
from rest_framework.exceptions import ValidationError

from . import engine
from .models import (
    MAX_CALENDAR_DAYS,
    MAX_DAILY_INTERVALS,
    MAX_GAP,
    MAX_HORIZON,
    MAX_NOTICE,
    MINUTES_PER_DAY,
    SLOT_INCREMENTS,
    IntervalKind,
    WindowMode,
)


def issue(field, code):
    raise ValidationError({field: [code]}, code=code)


class StrictSerializer(s.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and data.keys() - self.fields.keys():
            issue("non_field_errors", "unknown_field")
        return super().to_internal_value(data)


class LocalDate(s.DateField):
    def to_internal_value(self, value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            self.fail("invalid", format="YYYY-MM-DD")
        return super().to_internal_value(value)


@extend_schema_field({"type": "string", "pattern": r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"})
class Minute(s.Field):
    def __init__(self, *, end=False):
        self.end = end
        super().__init__()

    def to_internal_value(self, value):
        if self.end and value == "24:00":
            return MINUTES_PER_DAY
        if not isinstance(value, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value
        ):
            raise ValidationError("Enter a wall time as HH:mm.", code="invalid_schedule_time")
        hours, minutes = value.split(":")
        return int(hours) * 60 + int(minutes)

    def to_representation(self, value):
        return f"{value // 60:02}:{value % 60:02}"


@extend_schema_field({"type": "string", "pattern": r"^(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)$"})
class EndMinute(Minute):
    def __init__(self):
        super().__init__(end=True)


class AbsoluteMinute(s.DateTimeField):
    def to_internal_value(self, value):
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::00)?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            value,
        ):
            self.fail("invalid", format="RFC 3339 with an offset and minute precision")
        return super().to_internal_value(value)


class PolicyInput(StrictSerializer):
    mode = s.ChoiceField(choices=WindowMode.values)
    minimum_notice_minutes = s.IntegerField(min_value=0, max_value=MAX_NOTICE)
    rolling_days = s.IntegerField(min_value=1, max_value=MAX_HORIZON, allow_null=True, default=None)
    fixed_start_date = LocalDate(allow_null=True, default=None)
    fixed_end_date = LocalDate(allow_null=True, default=None)
    slot_increment_minutes = s.ChoiceField(choices=SLOT_INCREMENTS)
    appointment_gap_minutes = s.IntegerField(min_value=0, max_value=MAX_GAP)

    def validate(self, data):
        rolling, start, end = data["rolling_days"], data["fixed_start_date"], data["fixed_end_date"]
        if data["mode"] == WindowMode.FIXED:
            if rolling is not None:
                issue("rolling_days", "invalid_booking_window")
            if start is None or end is None or start > end:
                issue("fixed_end_date", "invalid_booking_window")
        elif rolling is None or start is not None or end is not None:
            issue("rolling_days", "invalid_booking_window")
        elif data["minimum_notice_minutes"] >= rolling * MINUTES_PER_DAY:
            issue("minimum_notice_minutes", "invalid_booking_window")
        return data


class PolicyOutput(PolicyInput):
    revision = s.CharField()
    timezone = s.CharField()


class WorkInterval(StrictSerializer):
    start = Minute()
    end = EndMinute()

    def validate(self, data):
        if data["start"] >= data["end"]:
            issue("end", "invalid_schedule_interval")
        return data


class WeeklyEntry(WorkInterval):
    weekday = s.IntegerField(min_value=0, max_value=6)
    kind = s.ChoiceField(choices=IntervalKind.values)


def validate_intervals(intervals):
    ordered = sorted(intervals)
    if len(ordered) > MAX_DAILY_INTERVALS:
        issue("intervals", "schedule_interval_limit")
    if any(left[1] > right[0] for left, right in pairwise(ordered)):
        issue("intervals", "overlapping_schedule_intervals")


class WeeklyInput(StrictSerializer):
    intervals = WeeklyEntry(many=True, max_length=7 * 2 * MAX_DAILY_INTERVALS)

    def validate(self, data):
        groups = defaultdict(list)
        for row in data["intervals"]:
            groups[row["weekday"], row["kind"]].append((row["start"], row["end"]))
        for intervals in groups.values():
            validate_intervals(intervals)
        for weekday in range(7):
            work = engine.merge(groups[weekday, IntervalKind.WORK])
            for start, end in groups[weekday, IntervalKind.BREAK]:
                if not any(left <= start and end <= right for left, right in work):
                    issue("intervals", "break_outside_work")
        return data


class WeeklyOutput(WeeklyInput):
    revision = s.CharField()


class OverrideInput(StrictSerializer):
    intervals = WorkInterval(many=True, max_length=MAX_DAILY_INTERVALS)

    def validate(self, data):
        validate_intervals((row["start"], row["end"]) for row in data["intervals"])
        return data


class DayOverride(OverrideInput):
    date = LocalDate()


class OverrideOutput(DayOverride):
    revision = s.CharField()


class OverridesOutput(s.Serializer):
    overrides = DayOverride(many=True)
    revision = s.CharField()


class BlockInput(StrictSerializer):
    starts_at = AbsoluteMinute(default_timezone=UTC)
    ends_at = AbsoluteMinute(default_timezone=UTC)

    def validate(self, data):
        if data["starts_at"] >= data["ends_at"]:
            issue("ends_at", "invalid_schedule_interval")
        return data


class BlockItem(s.Serializer):
    key = s.UUIDField()
    starts_at = s.DateTimeField(default_timezone=UTC)
    ends_at = s.DateTimeField(default_timezone=UTC)


class BlockOutput(BlockItem):
    revision = s.CharField()


class BlocksOutput(s.Serializer):
    blocks = BlockItem(many=True)
    revision = s.CharField()


class DateRange(StrictSerializer):
    max_days = 31
    horizon = MAX_CALENDAR_DAYS
    from_date = LocalDate()
    to = LocalDate()

    def get_fields(self):
        fields = super().get_fields()
        # The wire parameter is named "from". Python reserves that attribute name.
        field = fields.pop("from_date")
        field.source = None
        return {"from": field, **fields}

    def validate(self, data):
        first, stop = data["from"], data["to"]
        today = engine.local_date(self.context["now"])
        if not 1 <= (stop - first).days <= self.max_days:
            issue("to", "schedule_query_range")
        if first < today or stop > today + engine.DAY * (self.horizon + 1):
            issue("from", "schedule_date_out_of_range")
        return data


class OfferingInput(StrictSerializer):
    id = s.UUIDField()
    configuration_revision = s.RegexField(r"\A[1-9][0-9]{0,18}\Z", max_length=19)


class AvailabilityInput(DateRange):
    max_days = 7
    horizon = MAX_HORIZON
    offerings = OfferingInput(many=True, min_length=1, max_length=5)

    def validate(self, data):
        data = super().validate(data)
        if len({row["id"] for row in data["offerings"]}) != len(data["offerings"]):
            issue("offerings", "duplicate_parameter")
        return data


class AvailabilitySlot(s.Serializer):
    starts_at = s.DateTimeField(default_timezone=UTC)
    state = s.ChoiceField(choices=("AVAILABLE", "HELD", "BOOKED", "UNAVAILABLE"))


class AvailabilityOutput(s.Serializer):
    timezone = s.CharField()
    hold_creation_enabled = s.BooleanField()
    checkout_enabled = s.BooleanField()
    evaluated_at = s.DateTimeField(default_timezone=UTC)
    customer_duration_minutes = s.IntegerField()
    starts_at = s.ListField(child=s.DateTimeField(default_timezone=UTC))
    slots = AvailabilitySlot(many=True)


def parsed_date(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        issue("date", "invalid")
    try:
        return date.fromisoformat(value)
    except ValueError:
        issue("date", "invalid")
