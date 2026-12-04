from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from rest_framework import serializers

TEHRAN = ZoneInfo("Asia/Tehran")


@dataclass(frozen=True)
class Period:
    kind: str
    start: date
    end: date

    @property
    def bounds(self):
        return tuple(
            datetime.combine(value, time.min, tzinfo=TEHRAN).astimezone(UTC)
            for value in (self.start, self.end)
        )

    @property
    def grain(self):
        return "day" if (self.end - self.start).days <= 62 else "month"

    def as_dict(self):
        first, last = self.bounds
        return {
            "kind": self.kind,
            "start": self.start,
            "end": self.end,
            "start_utc": first,
            "end_utc": last,
            "grain": self.grain,
        }


class PeriodInput(serializers.Serializer):
    period = serializers.ChoiceField(
        choices=("weekly", "monthly", "yearly", "custom"), default="monthly"
    )
    anchor = serializers.DateField(required=False)
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)


def period_from(params, evaluated_at):
    serializer = PeriodInput(
        data={name: params[name] for name in PeriodInput().fields if name in params}
    )
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    kind = data["period"]
    if kind == "custom":
        start, end = data.get("start"), data.get("end")
        if "anchor" in data or start is None or end is None or not 1 <= (end - start).days <= 366:
            raise serializers.ValidationError({"period": ["Invalid date range."]})
    else:
        if "start" in data or "end" in data:
            raise serializers.ValidationError({"period": ["Invalid date range."]})
        anchor = data.get("anchor", evaluated_at.astimezone(TEHRAN).date())
        if not 1900 <= anchor.year <= 9998:
            raise serializers.ValidationError({"anchor": ["Invalid period anchor."]})
        if kind == "weekly":
            start = anchor - timedelta(days=(anchor.weekday() - 5) % 7)
            end = start + timedelta(days=7)
        elif kind == "monthly":
            start = anchor.replace(day=1)
            end = start + timedelta(days=monthrange(start.year, start.month)[1])
        else:
            start, end = date(anchor.year, 1, 1), date(anchor.year + 1, 1, 1)
    if start.year < 1900 or end.year > 9999:
        raise serializers.ValidationError({"period": ["Invalid date range."]})
    return Period(kind, start, end)
