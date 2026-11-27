from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from apps.catalog.models import BusinessCategory, Profession, ServiceTemplate
from apps.catalog.seed_data import SeedEntry
from apps.catalog.services import initialize_catalog
from django.db import connection, connections, transaction


@pytest.mark.postgresql
def test_concurrent_seed_runs_converge_on_one_set_of_rows_and_links(
    django_db_setup, django_db_blocker
):
    slug = f"concurrent-{uuid4().hex}"
    models_and_links = {
        ServiceTemplate: {"business_categories": (slug,), "professions": (slug,)},
        BusinessCategory: {"professions": (slug,)},
        Profession: {},
    }
    dataset = {
        model: {slug: SeedEntry({"slug": slug, "name": slug, "is_active": True}, links)}
        for model, links in models_and_links.items()
    }
    barrier = Barrier(2, timeout=8)

    def seed():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '8s'")
                cursor.execute("SET statement_timeout = '10s'")
            barrier.wait()
            result = initialize_catalog(dataset)
            return sum(result.created.values()), sum(result.links_created.values())
        finally:
            connections.close_all()

    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        try:
            with ThreadPoolExecutor(max_workers=2) as workers:
                futures = [workers.submit(seed) for _ in range(2)]
                results = [future.result(timeout=20) for future in futures]
            assert sorted(results) == [(0, 0), (3, 3)]
            for model, relations in models_and_links.items():
                owner = model.objects.get(slug=slug)
                for field in relations:
                    assert list(getattr(owner, field).values_list("slug", flat=True)) == [slug]
        finally:
            with transaction.atomic():
                for model in models_and_links:
                    model.objects.filter(slug=slug).delete()
