from io import StringIO
from uuid import UUID, uuid4

import pytest
from apps.accounts.models import User
from apps.accounts.services.authentication import ASSURANCE
from apps.accounts.services.errors import AccountError
from apps.locations.models import City, Country, Region, UserLocationPreference
from apps.locations.services import clear_preference, set_preference
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.db.models.deletion import ProtectedError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]
UNSET = {"city": None, "updated_at": None, "is_available": False}
BERLIN_ID = UUID("49feec88-9a21-503e-91dc-0de8a0b9c6de")


@pytest.fixture
def catalog():
    germany = Country.objects.create(code="DE", name="Germany")
    united_states = Country.objects.create(code="US", name="United States")
    berlin = Region.objects.create(country=germany, subdivision_suffix="BE", name="Berlin")
    bavaria = Region.objects.create(country=germany, subdivision_suffix="BY", name="Bavaria")
    colorado = Region.objects.create(
        country=united_states, subdivision_suffix="CO", name="Colorado"
    )
    return (
        City.objects.create(name="Berlin", region=berlin, timezone="Europe/Berlin"),
        City.objects.create(name="Munich", region=bavaria),
        City.objects.create(name="Berlin", region=colorado),
    )


def public_user(address="location-customer@example.invalid"):
    return User.objects.create_user(email=address, email_verified_at=timezone.now())


def browser_for(user, assurance="full"):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    session = client.session
    session[ASSURANCE] = assurance
    session.save()
    token = client.get(reverse("accounts_api:csrf")).json()["csrf_token"]
    return client, {"HTTP_X_CSRFTOKEN": token, "HTTP_ORIGIN": "http://testserver"}


def put_city(client, city_id, headers, **extra):
    return client.put(
        reverse("locations_api:me"),
        {"city_id": str(city_id), **extra},
        content_type="application/json",
        **headers,
    )


def assert_constraint(name, write):
    with pytest.raises(IntegrityError) as violation, transaction.atomic():
        write()
    assert violation.value.__cause__.diag.constraint_name == name


def test_country_and_region_identifiers_are_enforced(catalog):
    region = catalog[0].region
    assert_constraint(
        "locations_country_pkey", lambda: Country.objects.create(code="DE", name="Duplicate")
    )
    assert_constraint(
        "loc_country_code_ck", lambda: Country.objects.create(code="de", name="Noncanonical")
    )
    assert_constraint(
        "loc_region_subdivision_ck",
        lambda: Region.objects.create(
            country=region.country, subdivision_suffix="be", name="Wrong"
        ),
    )
    assert_constraint(
        "loc_region_subdivision_uniq",
        lambda: Region.objects.create(
            country=region.country, subdivision_suffix="BE", name="Other"
        ),
    )
    first = Region.objects.create(country=region.country, name="No code one")
    second = Region.objects.create(country=region.country, name="No code two")
    assert first.pk != second.pk
    assert first.code is None


def test_preference_and_hierarchy_protect_geographic_rows(catalog):
    city, _, _ = catalog
    user = public_user()
    saved = UserLocationPreference.objects.create(user=user, city=city)
    assert_constraint(
        "locations_userlocationpreference_pkey",
        lambda: UserLocationPreference.objects.create(user=user, city=city),
    )
    assert_constraint(
        "loc_city_name_ck", lambda: City.objects.create(region=city.region, name="  ")
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        City.objects.create(region_id=0, name="Orphan")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    for location in (city, city.region, city.region.country):
        with pytest.raises(ProtectedError):
            location.delete()

    user.delete()
    assert not UserLocationPreference.objects.filter(pk=saved.pk).exists()
    assert City.objects.filter(pk=city.pk).exists()


def test_public_catalog_filtering_search_and_disambiguation(catalog, django_assert_num_queries):
    berlin, _, american_berlin = catalog
    Country.objects.create(code="GB", name="United Kingdom", is_active=False)
    Region.objects.create(
        country=berlin.region.country, subdivision_suffix="SN", name="Saxony", is_active=False
    )
    client = Client()
    client.cookies[settings.SESSION_COOKIE_NAME] = "do-not-load-session"
    with django_assert_num_queries(1):
        countries = client.get(reverse("locations_api:countries")).json()
    assert [country["code"] for country in countries] == ["DE", "US"]

    regions = client.get(reverse("locations_api:regions"), {"country": "de"}).json()
    assert [region["code"] for region in regions] == ["DE-BY", "DE-BE"]
    assert regions[0]["country"] == {
        "code": "DE",
        "name": "Germany",
        "display_name": "Germany",
        "coverage": "not_imported",
    }
    for country in ("GB", "FR"):
        assert client.get(reverse("locations_api:regions"), {"country": country}).json() == []

    cities_path = reverse("locations_api:cities")
    with django_assert_num_queries(2):
        page = client.get(cities_path, {"search": "bEr"}).json()
    assert page["count"] == 2
    assert [city["id"] for city in page["results"]] == [str(berlin.pk), str(american_berlin.pk)]
    assert [city["region"]["code"] for city in page["results"]] == ["DE-BE", "US-CO"]
    result = client.get(cities_path, {"search": "ber", "country": "de"}).json()["results"]
    with django_assert_num_queries(1):
        detail = client.get(reverse("locations_api:city-detail", args=[berlin.pk])).json()
    assert result == [detail]
    assert detail["timezone"] == "Europe/Berlin"


def test_city_pages_keep_a_stable_tiebreaker_and_empty_shape(catalog):
    region = catalog[0].region
    cities = City.objects.bulk_create(
        [City(name="Repeated", region=region, id=UUID(int=index)) for index in range(26, 0, -1)]
    )
    client = Client()
    path = reverse("locations_api:cities")
    first = client.get(path, {"country": "DE", "search": "repeated"}).json()
    second = client.get(first["next"]).json()
    assert first["count"] == second["count"] == 26
    assert len(first["results"]) == 25
    assert len(second["results"]) == 1
    assert second["next"] is None and second["previous"]
    assert [item["id"] for item in first["results"] + second["results"]] == [
        str(city.pk) for city in reversed(cities)
    ]
    out_of_range = client.get(path, {"search": "repeated", "page": "3"})
    assert out_of_range.status_code == 404
    assert out_of_range.json()["error"]["code"] == "not_found"
    assert client.get(path, {"country": "FR"}).json() == {
        "count": 0,
        "next": None,
        "previous": None,
        "results": [],
    }


def test_full_session_can_manage_preference_without_changing_account_or_session(catalog):
    user = public_user()
    client, headers = browser_for(user)
    path = reverse("locations_api:me")
    session_before = client.session
    assert client.get(path).json() == UNSET

    response = put_city(client, catalog[0].pk, headers, country="de")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    saved = response.json()
    assert saved["is_available"] and saved["updated_at"]
    assert saved["city"]["id"] == str(catalog[0].pk)
    assert put_city(client, catalog[0].pk, headers).json() == saved
    assert client.get(path).json() == saved
    assert put_city(client, catalog[1].pk, headers).json()["city"]["id"] == str(catalog[1].pk)

    for _ in range(2):
        deleted = client.delete(path, **headers)
        assert deleted.status_code == 204 and not deleted.content
        assert deleted.headers["Cache-Control"] == "no-store"
    assert client.get(path).json() == UNSET
    current = User.objects.get(pk=user.pk)
    assert current.security_version == user.security_version
    assert current.is_active == user.is_active
    assert not current.is_profile_complete and not user.is_profile_complete
    assert client.session.session_key == session_before.session_key
    assert dict(client.session) == dict(session_before)


@pytest.mark.parametrize("target", ["city", "region", "country"])
def test_deactivation_preserves_preference_and_blocks_selection(catalog, target):
    city, _, other_city = catalog
    saved_user = public_user()
    new_user = public_user("other-location-customer@example.invalid")
    client, headers = browser_for(saved_user)
    newcomer, newcomer_headers = browser_for(new_user)
    before = put_city(client, city.pk, headers).json()
    record = {"city": city, "region": city.region, "country": city.region.country}[target]
    record.is_active = False
    record.save(update_fields=["is_active"])

    path = reverse("locations_api:me")
    assert client.get(path).json() == {**before, "is_available": False}
    assert UserLocationPreference.objects.get(user=saved_user).city_id == city.pk
    detail = client.get(reverse("locations_api:city-detail", args=[city.pk]))
    assert detail.status_code == 404
    assert detail.json()["error"]["code"] == "not_found"
    assert str(city.pk) not in {
        row["id"] for row in client.get(reverse("locations_api:cities")).json()["results"]
    }
    for owner, credential in ((client, headers), (newcomer, newcomer_headers)):
        rejected = put_city(owner, city.pk, credential)
        assert rejected.status_code == 400
        assert rejected.json()["error"]["fields"]["city_id"][0]["code"] == "invalid_location"
    assert newcomer.get(path).json() == UNSET
    assert put_city(client, other_city.pk, headers).status_code == 200
    assert client.delete(path, **headers).status_code == 204


def test_preference_rejects_invalid_inputs_and_cross_user_writes(catalog):
    customer, another = public_user(), public_user("other-location-customer@example.invalid")
    client, headers = browser_for(customer)
    city, alternative, _ = catalog
    saved = UserLocationPreference.objects.create(user=another, city=city)
    assert client.get(reverse("locations_api:me")).json() == UNSET

    for invalid_id, fields, error_field, code in (
        (city.pk, {"user_id": another.pk}, "non_field_errors", "unknown_field"),
        (city.pk, {"country": "US"}, "country", "country_mismatch"),
        (uuid4(), {}, "city_id", "invalid_location"),
    ):
        response = put_city(client, invalid_id, headers, **fields)
        assert response.status_code == 400
        assert response.json()["error"]["fields"][error_field][0]["code"] == code

    assert put_city(client, alternative.pk, headers).status_code == 200
    assert client.delete(reverse("locations_api:me"), **headers).status_code == 204
    saved.refresh_from_db()
    assert saved.city_id == city.pk
    assert not UserLocationPreference.objects.filter(user=customer).exists()


def test_authenticated_preference_mutations_require_csrf(catalog):
    user = public_user()
    client, headers = browser_for(user)
    path = reverse("locations_api:me")
    cross_origin = {**headers, "HTTP_ORIGIN": "https://foreign.example"}
    bad_token = {**headers, "HTTP_X_CSRFTOKEN": "x" * 64}
    for invalid in ({}, cross_origin, bad_token):
        assert put_city(client, catalog[0].pk, invalid).json()["error"]["code"] == "csrf_failed"
        assert client.delete(path, **invalid).json()["error"]["code"] == "csrf_failed"
    assert client.get(path).json() == UNSET


@pytest.mark.parametrize("account", ["restricted", "staff", "inactive"])
def test_nonpublic_or_restricted_sessions_cannot_use_preferences(catalog, account):
    user = public_user()
    if account in {"staff", "inactive"}:
        user.is_staff = account == "staff"
        user.is_active = account != "inactive"
        user.save(update_fields=("is_staff", "is_active"))
    client, headers = browser_for(
        user, assurance="restricted" if account == "restricted" else "full"
    )
    response = put_city(client, catalog[0].pk, headers)
    assert response.status_code == 403
    code = "authentication_required" if account == "inactive" else "forbidden"
    assert response.json()["error"]["code"] == code
    assert not UserLocationPreference.objects.filter(user=user).exists()


def test_mutations_revalidate_the_locked_actor_snapshot(catalog):
    user = public_user()
    city, alternative, _ = catalog
    set_preference(user, city_id=city.pk)
    User.objects.filter(pk=user.pk).update(security_version=F("security_version") + 1)
    with pytest.raises(AccountError) as stale_put:
        set_preference(user, city_id=alternative.pk)
    with pytest.raises(AccountError) as stale_delete:
        clear_preference(user)
    assert stale_put.value.code == stale_delete.value.code == "session_changed"
    assert UserLocationPreference.objects.get(user=user).city_id == city.pk


def test_seed_is_idempotent_and_preserves_inactive_catalog_and_preferences():
    call_command("seed_locations", stdout=StringIO())
    city = City.objects.get(pk=BERLIN_ID)
    user = public_user()
    preference = UserLocationPreference.objects.create(user=user, city=city)
    city.is_active = False
    city.save(update_fields=["is_active"])
    output = StringIO()
    call_command("seed_locations", stdout=output)
    assert output.getvalue().strip() == "Created 0 countries, 0 regions, and 0 cities."
    assert not City.objects.get(pk=city.pk).is_active
    assert UserLocationPreference.objects.get(pk=preference.pk).city_id == city.pk


def test_seed_conflict_rolls_back_new_rows_without_overwriting_existing_city():
    country = Country.objects.create(code="US", name="United States")
    region = Region.objects.create(country=country, subdivision_suffix="CO", name="Colorado")
    City.objects.create(id=BERLIN_ID, name="Existing city", region=region)
    with pytest.raises(CommandError, match="Existing city conflicts"):
        call_command("seed_locations", stdout=StringIO())
    assert not Country.objects.filter(code="DE").exists()
    assert City.objects.get(pk=BERLIN_ID).region_id == region.pk
