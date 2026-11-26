from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.locations.models import City, Country, Region, UserLocationPreference
from apps.locations.services import clear_preference, set_preference
from django.db import connection, connections, transaction
from django.utils import timezone


@pytest.fixture
def committed_locations(django_db_setup, django_db_blocker):
    """Use only these test-owned rows, with real commits visible to thread-local connections."""
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        with transaction.atomic():
            user = User.objects.create_user(
                email=f"locations-{uuid4().hex}@example.invalid", email_verified_at=timezone.now()
            )
            country = Country.objects.create(code="IS", name="Iceland")
            region = Region.objects.create(country=country, name="Capital Region")
            first = City.objects.create(region=region, name="Reykjavík")
            second = City.objects.create(region=region, name="Kópavogur")
        try:
            yield user, first, second
        finally:
            with transaction.atomic():
                user.delete()
                City.objects.filter(pk__in=[first.pk, second.pk]).delete()
                region.delete()
                country.delete()


@pytest.mark.postgresql
@pytest.mark.parametrize("other_action", ["first_put", "delete"])
def test_preference_writes_serialize_for_the_same_account(committed_locations, other_action):
    user, first, second = committed_locations
    if other_action == "delete":
        set_preference(user, city_id=first.pk)
    barrier = Barrier(2, timeout=8)

    def write(city_id):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '8s'")
                cursor.execute("SET statement_timeout = '10s'")
            actor = User.objects.get(pk=user.pk)
            barrier.wait()
            if city_id is None:
                clear_preference(actor)
                return None
            return set_preference(actor, city_id=city_id).city_id
        finally:
            connections.close_all()

    other_city = None if other_action == "delete" else first.pk
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(write, (other_city, second.pk), timeout=20))
    assert results == [other_city, second.pk]
    rows = list(UserLocationPreference.objects.filter(user=user).values_list("city_id", flat=True))
    if other_action == "delete":
        assert rows in ([], [second.pk])
    else:
        assert rows in ([first.pk], [second.pk])
