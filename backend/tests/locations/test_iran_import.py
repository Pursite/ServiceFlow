from copy import deepcopy

import pytest
from apps.accounts.models import User
from apps.locations.iran_import import parse, prune, publish, read_file
from apps.locations.models import City, Country, IranCatalogRelease, Region, UserLocationPreference
from apps.locations.selectors import active_cities, active_regions
from django.db import transaction
from django.utils import timezone


@pytest.fixture
def dataset_rows():
    return (
        [{"id": 21, "name": "استان آزمایشی", "slug": "test-province", "tel_prefix": "000"}],
        [
            {
                "id": 101,
                "name": "شهر آزمایشی",
                "slug": "test-city",
                "province_id": 21,
                "county_id": 31,
                "district_id": 41,
            }
        ],
        {
            "provenance": "Synthetic test data",
            "provinces": {"21": "Test province"},
            "cities": {"101": "Test city"},
        },
    )


@pytest.mark.parametrize("invalid", ("duplicate", "parent", "partial_english", "schema", "id"))
def test_parse_rejects_invalid_dataset(dataset_rows, invalid):
    provinces, cities, english = deepcopy(dataset_rows)
    count = 1
    if invalid == "duplicate":
        cities += cities
        count = 2
    elif invalid == "parent":
        cities[0]["province_id"] = 91
    elif invalid == "partial_english":
        english["cities"].clear()
    elif invalid == "schema":
        cities[0]["zone_id"] = 99
    elif invalid == "id":
        cities[0]["district_id"] = False
    with pytest.raises(ValueError):
        parse(provinces, cities, english, counts=(1, count))


def test_read_file_rejects_corrupt_release_asset(tmp_path):
    (tmp_path / "cities-filtered.json").write_text("[]")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        read_file(tmp_path, "cities-filtered.json", "a" * 64)


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
def test_publication_preserves_mapped_and_protected_legacy_rows(dataset_rows):
    dataset = parse(*dataset_rows, counts=(1, 1), hashes={"fixture": "synthetic"})
    ir = Country.objects.create(code="IR", name="Iran")
    province = Region.objects.create(country=ir, name="استان آزمایشی")
    existing = City.objects.create(region=province, name="شهر آزمایشی")
    foreign = Country.objects.create(code="US", name="Foreign")
    protected = City.objects.create(name="Referenced", fallback_country=foreign)
    removable = City.objects.create(name="Unreferenced", fallback_country=foreign)
    user = User.objects.create_user(
        email="iran-import@example.invalid", email_verified_at=timezone.now()
    )
    UserLocationPreference.objects.create(user=user, city=protected)
    crosswalk = {"provinces": {"21": province.pk}, "cities": {"101": str(existing.pk)}}
    with transaction.atomic():
        assert publish(dataset, crosswalk)
        assert not publish(dataset, crosswalk)
        assert IranCatalogRelease.objects.filter(is_current=True).count() == 1
        assert [row.pk for row in active_regions()] == [province.pk]
        assert list(active_cities().values_list("pk", flat=True)) == [existing.pk]
        assert prune(10) == {"cities_removed": 1, "regions_removed": 0, "countries_removed": 0}
    assert not City.objects.filter(pk=removable.pk).exists()
    assert UserLocationPreference.objects.get(user=user).city_id == protected.pk
    assert not Country.objects.get(code="US").is_active
