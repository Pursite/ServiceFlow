import json
from logging import Formatter


class MetadataFormatter(Formatter):
    """Keep third-party diagnostics free of request data and exception payloads."""

    def format(self, record):
        return f"{record.levelname} {record.name}"


class SchedulingFormatter(Formatter):
    """Record safe request outcomes without formatting request data or exceptions."""

    def format(self, record):
        return json.dumps(
            {
                "event": "scheduling_request",
                "route": record.route,
                "status": record.status,
                "outcome": record.outcome,
                "elapsed_ms": record.elapsed_ms,
                "request_id": record.request_id,
            }
        )
