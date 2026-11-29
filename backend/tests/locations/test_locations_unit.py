import json
from uuid import UUID

import pytest
from apps.locations.api.serializers import PreferenceInput, PreferenceResponse
from apps.locations.management.commands.seed_locations import DATASET, read_dataset
from apps.locations.models import City, Country, Region, UserLocationPreference
from django.conf import settings
from django.core.management.base import CommandError
from django.middleware.csrf import get_token
from django.test import Client, RequestFactory
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone

BERLIN_ID = "49feec88-9a21-503e-91dc-0de8a0b9c6de"


def test_landing_is_public_and_never_accesses_session_data():
    # pytest-django blocks database access for this test.
    client = Client()
    anonymous = client.get(reverse("landing"))
    assert anonymous.status_code == 200
    assert b"<h1><bdi>ServiceFlow</bdi></h1>" in anonymous.content
    assert b"<a " not in anonymous.content
    assert settings.SESSION_COOKIE_NAME not in anonymous.cookies

    client.cookies[settings.SESSION_COOKIE_NAME] = "session-value-must-not-be-read"
    cookie_request = client.get("/")
    assert b'<html lang="fa" dir="rtl">' in cookie_request.content
    assert settings.SESSION_COOKIE_NAME not in cookie_request.cookies
    assert "Cookie" in cookie_request.headers.get("Vary", "")
    assert client.head("/").status_code == 200
    assert client.post("/").status_code == 405


def test_landing_keeps_existing_namespaces_and_frontend_paths():
    assert resolve("/admin/").view_name == "admin:index"
    assert resolve("/api/v1/account/auth/csrf/").view_name == "accounts_api:csrf"
    assert resolve("/api/v1/schema/").view_name == "api-schema"
    assert resolve("/api/v1/locations/cities/").view_name == "locations_api:cities"
    for path in ("/login", "/signup", "/app"):
        with pytest.raises(Resolver404):
            resolve(path)


@pytest.mark.parametrize("method", ["put", "delete"])
def test_anonymous_preference_writes_require_csrf_and_full_session(method):
    client = Client(enforce_csrf_checks=True)
    path = reverse("locations_api:me")
    send = getattr(client, method)
    no_csrf = send(path, "{}", content_type="application/json")
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"
    assert no_csrf.headers["Cache-Control"] == "no-store"

    request = RequestFactory().get("/")
    token = get_token(request)
    client.cookies[settings.CSRF_COOKIE_NAME] = request.META["CSRF_COOKIE"]
    anonymous = send(path, "{}", content_type="application/json", HTTP_X_CSRFTOKEN=token)
    assert anonymous.status_code == 403
    assert anonymous.json()["error"]["code"] == "authentication_required"


def test_anonymous_cannot_read_preference():
    response = Client().get(reverse("locations_api:me"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "authentication_required"
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "path",
    [
        "regions/",
        "regions/?country=DEU",
        "regions/?country=DE&country=US",
        "cities/?country=ß",
        "cities/?search=%01Berlin",
        "cities/?search=" + "x" * 101,
        "cities/?page=0",
        "cities/?page=1.0",
        "cities/?page=last",
        "cities/not-a-uuid/",
    ],
)
def test_invalid_filters_fail_before_querying_the_catalog(path):
    client = Client()
    client.cookies[settings.SESSION_COOKIE_NAME] = "session-value-must-not-be-read"
    response = client.get("/api/v1/locations/" + path)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("city_id", [None, 1, False, "1", "a" * 32, "wrong"])
def test_preference_input_rejects_noncanonical_identifiers(city_id):
    serializer = PreferenceInput(data={"city_id": city_id})
    assert not serializer.is_valid()
    assert "city_id" in serializer.errors


def test_preference_input_normalizes_country_and_rejects_extra_fields():
    serializer = PreferenceInput(data={"city_id": BERLIN_ID, "country": "de"})
    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data == {"city_id": UUID(BERLIN_ID), "country": "DE"}
    serializer = PreferenceInput(data={"city_id": BERLIN_ID, "user_id": 10})
    assert not serializer.is_valid()
    assert serializer.errors["non_field_errors"][0].code == "unknown_field"


def test_saved_city_representation_keeps_metadata_when_parent_is_unavailable():
    country = Country(code="DE", name="Germany")
    region = Region(pk=1, country=country, subdivision_suffix="BE", name="Berlin")
    city = City(id=UUID(BERLIN_ID), region=region, name="Berlin", timezone="Europe/Berlin")
    preference = UserLocationPreference(city=city, updated_at=timezone.now())

    available = PreferenceResponse(preference).data
    assert available["is_available"] is True
    assert available["city"] == {
        "id": BERLIN_ID,
        "name": "Berlin",
        "display_name": "Berlin",
        "timezone": "Europe/Berlin",
        "region": {"id": 1, "code": "DE-BE", "name": "Berlin", "display_name": "Berlin"},
        "country": {
            "code": "DE",
            "name": "Germany",
            "display_name": "Germany",
            "coverage": "not_imported",
        },
    }
    country.is_active = False
    assert PreferenceResponse(preference).data == {**available, "is_available": False}


def test_bundled_data_has_verified_references_and_stable_city_ids():
    countries, regions, cities = read_dataset(DATASET)
    assert set(countries) == {"DE"}
    assert set(regions) == {"DE-BE", "DE-HH", "DE-BY"}
    assert {city.name for city, _ in cities.values()} == {"Berlin", "Hamburg", "Munich"}
    berlin, region = cities[UUID(BERLIN_ID)]
    assert berlin.timezone == "Europe/Berlin"
    assert region == regions["DE-BE"].code


@pytest.mark.parametrize(
    ("section", "changes"),
    [
        ("countries", {"code": "de"}),
        ("regions", {"code": "DE-"}),
        ("regions", {"code": "US-CA"}),
        ("cities", {"region": "DE-SN"}),
        ("cities", {"source_id": "Berlin"}),
        ("cities", {"timezone": "Europe/Not_A_Zone"}),
        ("cities", {"name": "   "}),
    ],
)
def test_invalid_seed_dataset_is_rejected_before_database_access(tmp_path, section, changes):
    seed = json.loads(DATASET.read_text(encoding="utf-8"))
    seed[section][0].update(changes)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(seed), encoding="utf-8")
    with pytest.raises(CommandError, match="location dataset is invalid"):
        read_dataset(path)


@pytest.mark.parametrize("section", ["countries", "regions", "cities"])
def test_seed_rejects_duplicate_identities(tmp_path, section):
    seed = json.loads(DATASET.read_text(encoding="utf-8"))
    seed[section].append(seed[section][0])
    path = tmp_path / "duplicate.json"
    path.write_text(json.dumps(seed), encoding="utf-8")
    with pytest.raises(CommandError, match="location dataset is invalid"):
        read_dataset(path)
