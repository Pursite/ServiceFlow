import pytest
from apps.notifications.models import NotificationDedupe, NotificationDelivery
from django.conf import settings


@pytest.fixture
def notification_keys(settings):
    settings.AUTH_DELIVERY_KEYS = {"v1": b"a" * 32, "v2": b"b" * 32}
    settings.AUTH_DELIVERY_ACTIVE_KEY_ID = "v1"
    settings.NOTIFICATIONS_DEDUPE_KEYS = {"v1": b"c" * 32, "v2": b"d" * 32}
    settings.NOTIFICATIONS_DEDUPE_ACTIVE_KEY_ID = "v1"


@pytest.fixture
def notifications_commit_db(django_db_setup, django_db_blocker):
    if settings.DATABASES["default"]["NAME"] != "serviceflow_test_notifications":
        pytest.skip(
            "Provision and authorize the dedicated serviceflow_test_notifications database."
        )
    with django_db_blocker.unblock():
        models = (NotificationDelivery, NotificationDedupe)
        assert not any(model.objects.exists() for model in models), "Expected an empty test outbox."
        try:
            yield
        finally:
            for model in models:
                model.objects.all().delete()
