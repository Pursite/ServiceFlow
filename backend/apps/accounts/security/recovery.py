from datetime import UTC, datetime, timedelta
from itertools import islice
from uuid import uuid4

from config.redis_clients import redis_client
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.accounts.models import SecurityAdmission, SecurityRuntimeState

from .repository import MAX_RATE_WINDOW_SECONDS, Epoch, SecurityRepository, SecurityUnavailable

CLEANUP_MARGIN = timedelta(minutes=5)
REPLAY_BATCH_SIZE = 200


def security_repository():
    if not settings.ACCOUNTS_REDIS_SECURITY_ENABLED:
        raise SecurityUnavailable()
    return SecurityRepository(redis_client(settings.REDIS_SECURITY))


def recover_if_needed(repository):
    run_id, marker = repository.probe()
    try:
        state = SecurityRuntimeState.objects.filter(pk=1).first()
        if state and state.epoch and state.redis_run_id == run_id:
            epoch = Epoch(state.epoch, run_id)
            if marker == epoch.marker:
                return epoch

        SecurityRuntimeState.objects.get_or_create(pk=1)
        with transaction.atomic(durable=True):
            state = SecurityRuntimeState.objects.select_for_update(nowait=True).get(pk=1)
            run_id, marker = repository.probe()
            if state.epoch and state.redis_run_id == run_id:
                epoch = Epoch(state.epoch, run_id)
                if marker == epoch.marker:
                    return epoch

            epoch = Epoch(uuid4(), run_id)
            repository.begin_rebuild(epoch)
            threshold = timezone.now() - timedelta(seconds=MAX_RATE_WINDOW_SECONDS) - CLEANUP_MARGIN
            rows = (
                SecurityAdmission.objects.filter(
                    expires_at__gt=timezone.now(), admitted_at__gte=threshold
                )
                .order_by("expires_at", "id")
                .values_list("id", "admitted_at", "dimensions")
                .iterator(chunk_size=REPLAY_BATCH_SIZE)
            )
            while batch := list(islice(rows, REPLAY_BATCH_SIZE)):
                repository.replay_admissions(
                    epoch,
                    ((key.hex, int(when.timestamp() * 1000), dims) for key, when, dims in batch),
                )
            repository.publish_rebuild(epoch)
            state.epoch = epoch.id
            state.redis_run_id = epoch.run_id
            state.activated_at = timezone.now()
            state.save(update_fields=("epoch", "redis_run_id", "activated_at"))
        return epoch
    except DatabaseError:
        raise SecurityUnavailable() from None


def fence_epoch(epoch):
    """Keep the checked epoch stable until the current PostgreSQL transaction commits."""
    if not connection.in_atomic_block:
        raise RuntimeError("The security epoch fence needs a PostgreSQL transaction.")
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT epoch, redis_run_id FROM accounts_securityruntimestate
                WHERE id = 1 FOR SHARE NOWAIT
                """
            )
            if cursor.fetchone() != (epoch.id, epoch.run_id):
                raise SecurityUnavailable()
    except DatabaseError:
        raise SecurityUnavailable() from None


def admit(repository, operation, binding, limits):
    epoch = recover_if_needed(repository)
    permit = repository.reserve(epoch, operation, binding, limits)
    admitted_at = datetime.fromtimestamp(permit.admitted_ms / 1000, UTC)
    try:
        with transaction.atomic(durable=True):
            fence_epoch(epoch)
            SecurityAdmission.objects.create(
                id=permit.id,
                epoch=epoch.id,
                operation=permit.operation,
                admitted_at=admitted_at,
                expires_at=admitted_at
                + timedelta(seconds=MAX_RATE_WINDOW_SECONDS)
                + CLEANUP_MARGIN,
                dimensions=permit.dimensions,
            )
    except DatabaseError:
        raise SecurityUnavailable() from None
    repository.confirm(permit)
    return permit
