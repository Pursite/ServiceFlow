"""Copy legacy transport history without creating sendable notifications."""

from itertools import islice

from django.db import migrations

BATCH_SIZE = 500
SOURCE_FIELDS = (
    "id",
    "challenge_id",
    "channel",
    "template",
    "state",
    "attempt_count",
    "provider_route",
    "created_at",
    "expires_at",
    "send_started_at",
    "finished_at",
    "outcome_code",
)
SAFE_TEMPLATES = {
    "email": frozenset({"confirm_email", "reclaim_email", "change_email", "security_notice"}),
    "sms": frozenset(
        {"phone_login", "verify_phone", "change_phone", "reauth_phone", "set_password"}
    ),
}
SAFE_ROUTES = {
    "email": frozenset({"file-email", "test-email", "django-email", "django-smtp", "smtp"}),
    "sms": frozenset({"fake-sms"}),
}
SAFE_OUTCOMES = {
    "accepted": frozenset({"accepted"}),
    "failed": frozenset(
        {"failed", "permanent_rejection", "retryable_rejection", "attempt_limit", "invalid_payload"}
    ),
    "unknown": frozenset({"unknown", "unresolved_submission", "provider_outcome_unknown"}),
    "cancelled": frozenset({"cancelled", "guard_cancelled"}),
    "expired": frozenset({"expired", "deadline_elapsed"}),
}


def _history_values(source):
    state = source["state"]
    if state in ("queued", "claimed", "send_started"):
        possible_submission = (
            state == "send_started"
            or source["attempt_count"] > 0
            or source["send_started_at"] is not None
        )
        state = "unknown" if possible_submission else "cancelled"
    channel = source["channel"]
    if state not in SAFE_OUTCOMES or channel not in SAFE_TEMPLATES:
        raise RuntimeError(f"Unsupported legacy notification metadata for {source['id']}.")

    template = source["template"]
    route = source["provider_route"]
    outcome = source["outcome_code"]
    finished = source["finished_at"]
    delivery = {
        "id": source["id"],
        "channel": channel,
        "template": template if template in SAFE_TEMPLATES[channel] else "legacy_unknown",
        "locale": "und",
        "correlation_id": source["challenge_id"],
        "guard_ref": None,
        "provider_route": route if route in SAFE_ROUTES[channel] else "",
        "envelope_version": None,
        "key_id": None,
        "nonce": None,
        "ciphertext": None,
        "state": state,
        "created_at": source["created_at"],
        "expires_at": source["expires_at"],
        "next_attempt_at": finished if finished is not None else source["expires_at"],
        "attempt_count": 0,
        "dispatch_token": None,
        "dispatch_until": None,
        "worker_token": None,
        "worker_until": None,
        "finished_at": finished,
        "outcome_code": outcome if outcome in SAFE_OUTCOMES[state] else f"legacy_{state}",
        "is_legacy": True,
        "historical_attempt_count": source["attempt_count"],
    }
    started = source["send_started_at"]
    if (
        started is None
        or source["attempt_count"] < 1
        or started < source["created_at"]
        or (finished is not None and started > finished)
    ):
        return delivery, None

    # Legacy send_started rows have no recorded completion. Keep the attempt
    # start and leave the unknown outcome on the terminal delivery record.
    attempt = {
        "delivery_id": source["id"],
        "number": source["attempt_count"],
        "provider_route": delivery["provider_route"] or "legacy_unknown",
        "started_at": started,
        "completed_at": None,
        "outcome": "",
        "retryable": False,
        "idempotency_key": None,
        "idempotency_until": None,
    }
    return delivery, attempt


def import_legacy_delivery_history(apps, schema_editor):
    source_model = apps.get_model("accounts", "AuthenticationDelivery")
    delivery_model = apps.get_model("notifications", "NotificationDelivery")
    attempt_model = apps.get_model("notifications", "DeliveryAttempt")
    connection = schema_editor.connection
    if connection.vendor != "postgresql" or not connection.in_atomic_block:
        raise RuntimeError("Legacy notification import requires an atomic PostgreSQL migration.")

    alias = connection.alias
    source = source_model.objects.using(alias)
    deliveries = delivery_model.objects.using(alias)
    attempts = attempt_model.objects.using(alias)
    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        # Fail rather than waiting indefinitely behind an unexpected writer.
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute(f"LOCK TABLE {quote(source_model._meta.db_table)} IN SHARE MODE")
        tables = ", ".join(quote(model._meta.db_table) for model in (delivery_model, attempt_model))
        cursor.execute(f"LOCK TABLE {tables} IN SHARE ROW EXCLUSIVE MODE")

    source_count = source.count()
    imported_attempt_count = 0
    rows = source.order_by("id").values(*SOURCE_FIELDS).iterator(chunk_size=BATCH_SIZE)
    while batch := list(islice(rows, BATCH_SIZE)):
        projected = [_history_values(row) for row in batch]
        ids = [delivery["id"] for delivery, _ in projected]
        existing_deliveries = {
            row["id"]: row for row in deliveries.filter(pk__in=ids).values(*projected[0][0])
        }
        existing_attempts = {}
        attempt_fields = (
            "delivery_id",
            "number",
            "provider_route",
            "started_at",
            "completed_at",
            "outcome",
            "retryable",
            "idempotency_key",
            "idempotency_until",
        )
        for row in attempts.filter(delivery_id__in=existing_deliveries).values(*attempt_fields):
            existing_attempts.setdefault(row["delivery_id"], []).append(row)

        new_deliveries = []
        new_attempts = []
        for delivery, attempt in projected:
            identifier = delivery["id"]
            expected_attempts = [attempt] if attempt is not None else []
            imported_attempt_count += len(expected_attempts)
            if identifier in existing_deliveries:
                if (
                    existing_deliveries[identifier] != delivery
                    or existing_attempts.get(identifier, []) != expected_attempts
                ):
                    raise RuntimeError(f"Legacy notification history collision for {identifier}.")
                continue
            new_deliveries.append(delivery_model(**delivery))
            if attempt is not None:
                new_attempts.append(attempt_model(**attempt))
        deliveries.bulk_create(new_deliveries, batch_size=BATCH_SIZE)
        attempts.bulk_create(new_attempts, batch_size=BATCH_SIZE)

    # Every source UUID was inserted or matched exactly. The counts also
    # detect unexpected legacy target rows or extra attempts.
    if (
        deliveries.filter(is_legacy=True).count() != source_count
        or attempts.filter(delivery__is_legacy=True).count() != imported_attempt_count
    ):
        raise RuntimeError("Legacy notification history reconciliation failed.")


class Migration(migrations.Migration):
    atomic = True
    dependencies = [
        ("notifications", "0001_initial"),
        ("accounts", "0002_phoneownershiprevision_securityadmission_and_more"),
    ]
    operations = [migrations.RunPython(import_legacy_delivery_history)]
