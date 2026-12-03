import logging
from collections import defaultdict
from time import perf_counter

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.common.api_messages import error_body, field_message
from apps.tenants import api as tenant_api

from . import booking_boundary, engine, rate_limits, selectors, services
from . import serializers as s

DATES = tuple(OpenApiParameter(name, OpenApiTypes.DATE, required=True) for name in ("from", "to"))
request_log = logging.getLogger("serviceflow.scheduling.requests")
MONITORED_OUTCOMES = {
    "rate_limited",
    "security_unavailable",
    "stale_revision",
    "schedule_interval_conflict",
    "schedule_has_active_bookings",
    "schedule_booking_check_unavailable",
    "schedule_read_unavailable",
}
ETAG = OpenApiParameter("ETag", str, OpenApiParameter.HEADER, response=[200, 201, 204])


def data_for(serializer_class, payload, now=None):
    serializer = serializer_class(data=payload, context={"now": now})
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def present(serializer_class, payload, policy, *, status=200):
    return tenant_api.with_revision(
        serializer_class({**payload, "revision": policy.revision}).data,
        policy,
        status,
    )


def interval(start, end):
    return {"start": start, "end": end}


def block_item(row):
    return {"key": row.key, "starts_at": row.timespan.lower, "ends_at": row.timespan.upper}


def validation_fields(value, path=""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from validation_fields(child, f"{path}.{key}" if path else key)
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        if value:
            key = path or "non_field_errors"
            yield key, [{"code": item, "message": field_message(key, item)} for item in value]
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from validation_fields(child, f"{path}.{index}")


class SchedulingView(tenant_api.PrivateView):
    operation = "mutation"

    def dispatch(self, request, *args, **kwargs):
        started = perf_counter()
        response = super().dispatch(request, *args, **kwargs)
        body = getattr(response, "data", None)
        code = body.get("error", {}).get("code") if isinstance(body, dict) else None
        request_log.info(
            "Scheduling request",
            extra={
                "route": type(self).__name__,
                "status": response.status_code,
                "outcome": code if code in MONITORED_OUTCOMES else "response",
                "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                "request_id": response.headers.get("X-Request-ID"),
            },
        )
        return response

    def check_permissions(self, request):
        super().check_permissions(request)
        if request.method in ("POST", "PUT", "DELETE"):
            rate_limits.require_budget(request, self.operation)

    def get_exception_handler(self):
        def handle(error, context):
            if isinstance(error, ValidationError):
                fields = dict(validation_fields(error.get_codes()))
                return Response(error_body("validation_error", fields=fields), status=400)
            return tenant_api.api_exception(error, context)

        return handle


class PolicyView(SchedulingView):
    @staticmethod
    def render_policy(policy):
        payload = {field: getattr(policy, field) for field in s.PolicyInput().fields}
        return present(s.PolicyOutput, {**payload, "timezone": engine.TEHRAN.key}, policy)

    @tenant_api.schema(s.PolicyOutput, query=(ETAG,))
    def get(self, request, tenant_id):
        return self.render_policy(
            selectors.current_policy(selectors.owned_profile_id(request, tenant_id))
        )

    @tenant_api.schema(s.PolicyOutput, s.PolicyInput, version=True, query=(ETAG,))
    def put(self, request, tenant_id):
        data = data_for(s.PolicyInput, request.data)
        policy, _ = services.update(
            request, tenant_id, tenant_api.revision(request), "policy", data
        )
        return self.render_policy(policy)


class WeeklyView(SchedulingView):
    @tenant_api.schema(s.WeeklyOutput, query=(ETAG,))
    def get(self, request, tenant_id):
        profile_id = selectors.owned_profile_id(request, tenant_id)
        policy, rows = selectors.stable_read(
            profile_id,
            lambda policy: list(selectors.weekly_rows(profile_id)) if policy else [],
        )
        entries = [
            {
                "weekday": row.weekday,
                "kind": row.kind,
                **interval(row.minutes.lower, row.minutes.upper),
            }
            for row in rows
        ]
        return present(s.WeeklyOutput, {"intervals": entries}, policy)

    @tenant_api.schema(s.WeeklyOutput, s.WeeklyInput, version=True, query=(ETAG,))
    def put(self, request, tenant_id):
        data = data_for(s.WeeklyInput, request.data)
        rows = sorted(
            (row["weekday"], row["kind"], row["start"], row["end"]) for row in data["intervals"]
        )
        policy, _ = services.update(
            request, tenant_id, tenant_api.revision(request), "weekly", rows
        )
        entries = [
            {"weekday": day, "kind": kind, **interval(start, end)} for day, kind, start, end in rows
        ]
        return present(s.WeeklyOutput, {"intervals": entries}, policy)


class OverrideList(SchedulingView):
    query_fields = ("from", "to")

    @tenant_api.schema(s.OverridesOutput, query=(*DATES, ETAG))
    def get(self, request, tenant_id):
        profile_id = selectors.owned_profile_id(request, tenant_id)
        data = data_for(s.DateRange, request.query_params, timezone.now())
        policy, rows = selectors.stable_read(
            profile_id,
            lambda policy: (
                list(selectors.override_rows(profile_id, data["from"], data["to"]))
                if policy
                else []
            ),
        )
        groups = defaultdict(list)
        for row in rows:
            groups[row.date].append(interval(row.minutes.lower, row.minutes.upper))
        return present(
            s.OverridesOutput,
            {
                "overrides": [{"date": day, "intervals": values} for day, values in groups.items()],
            },
            policy,
        )


class OverrideView(SchedulingView):
    @tenant_api.schema(s.OverrideOutput, s.OverrideInput, version=True, query=(ETAG,))
    def put(self, request, tenant_id, date):
        day = s.parsed_date(date)
        data = data_for(s.OverrideInput, request.data)
        rows = sorted((row["start"], row["end"]) for row in data["intervals"])
        policy, _ = services.update(
            request, tenant_id, tenant_api.revision(request), "overrides", rows, key=day
        )
        return present(
            s.OverrideOutput, {"date": day, "intervals": [interval(*row) for row in rows]}, policy
        )


class BlockList(SchedulingView):
    query_fields = ("from", "to")

    @tenant_api.schema(s.BlocksOutput, query=(*DATES, ETAG))
    def get(self, request, tenant_id):
        profile_id = selectors.owned_profile_id(request, tenant_id)
        now = timezone.now()
        data = data_for(s.DateRange, request.query_params, now)
        start, stop = max(now, engine.midnight(data["from"])), engine.midnight(data["to"])
        policy, rows = selectors.stable_read(
            profile_id,
            lambda policy: list(selectors.block_rows(profile_id, start, stop)) if policy else [],
        )
        return present(s.BlocksOutput, {"blocks": [block_item(row) for row in rows]}, policy)


class BlockView(SchedulingView):
    @tenant_api.schema(
        {200: s.BlockOutput, 201: s.BlockOutput, **tenant_api.ERRORS},
        s.BlockInput,
        version=True,
        query=(ETAG,),
    )
    def put(self, request, tenant_id, key):
        data = data_for(s.BlockInput, request.data)
        span = data["starts_at"], data["ends_at"]
        policy, created = services.update(
            request, tenant_id, tenant_api.revision(request), "blocks", span, key=key
        )
        return present(s.BlockOutput, {"key": key, **data}, policy, status=201 if created else 200)

    @tenant_api.schema(
        {204: None, **tenant_api.ERRORS}, version=True, query=(tenant_api.CSRF, ETAG)
    )
    def delete(self, request, tenant_id, key):
        policy, _ = services.update(
            request, tenant_id, tenant_api.revision(request), "blocks", None, key=key
        )
        return tenant_api.with_revision(None, policy, status=204)


class AvailabilityView(SchedulingView):
    operation = "availability"

    @tenant_api.schema(s.AvailabilityOutput, s.AvailabilityInput)
    def post(self, request, tenant_id, provider_id):
        now = booking_boundary.availability_time()
        data = data_for(s.AvailabilityInput, request.data, now)
        data = selectors.availability(
            tenant_id, provider_id, data, now, customer_id=request.user.pk
        )
        from apps.bookings.services import checkout_enabled, hold_creation_enabled

        data["hold_creation_enabled"] = hold_creation_enabled()
        data["checkout_enabled"] = checkout_enabled()
        return Response(s.AvailabilityOutput(data).data)
