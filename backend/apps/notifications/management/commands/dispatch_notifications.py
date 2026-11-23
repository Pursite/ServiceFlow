import logging
from time import sleep
from uuid import uuid4

from config.celery import app
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from apps.notifications.models import NotificationDelivery, State
from apps.notifications.tasks import QUEUE, TASK_NAME
from apps.notifications.worker import BATCH_SIZE, LEASE, reap_expired


def reserve_dispatch_batch():
    now = timezone.now()
    with transaction.atomic():
        rows = list(
            NotificationDelivery.objects.select_for_update(skip_locked=True)
            .filter(state=State.QUEUED, next_attempt_at__lte=now, expires_at__gt=now)
            .filter(Q(dispatch_until__isnull=True) | Q(dispatch_until__lte=now))
            .order_by("next_attempt_at", "created_at", "id")[:BATCH_SIZE]
        )
        for row in rows:
            row.dispatch_token = uuid4()
            row.dispatch_until = now + LEASE
        NotificationDelivery.objects.bulk_update(rows, ["dispatch_token", "dispatch_until"])
    return [row.id for row in rows]


class Command(BaseCommand):
    help = "Dispatch committed notification deliveries and recover expired claims."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run one dispatcher iteration.")

    def handle(self, *args, **options):
        if not settings.NOTIFICATIONS_DISPATCH_ENABLED:
            raise CommandError("Notification dispatch is disabled.")
        if not settings.CELERY_BROKER_URL:
            raise CommandError("The Notifications Redis broker is required.")
        broker_unavailable = False
        while True:
            reap_expired()
            for delivery_id in reserve_dispatch_batch():
                try:
                    app.send_task(TASK_NAME, args=[str(delivery_id)], queue=QUEUE, retry=False)
                except OperationalError, RedisError, OSError:
                    # Keep all reservations. They become due again after their lease.
                    if not broker_unavailable:
                        logging.getLogger("serviceflow.notifications.broker_unavailable").warning(
                            "Notification publication could not be confirmed."
                        )
                    broker_unavailable = True
                    break
                else:
                    broker_unavailable = False
            if options["once"]:
                return
            sleep(2)
