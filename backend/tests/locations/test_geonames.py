import hashlib
import json
from io import StringIO
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZipFile

import pytest
from apps.accounts.models import User
from apps.locations import geonames_import
from apps.locations.geonames_source import BASE_URL, DEMO_CITY_IDS, SourceError, read_manifest
from apps.locations.models import City, Country, GeoNamesImport, Region, UserLocationPreference
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.utils import timezone


def feature(identifier, name, country, admin1, code="PPL", zone="", kind="P"):
    return (
        identifier,
        name,
        "",
        "",
        0,
        0,
        kind,
        code,
        country,
        "",
        admin1,
        "",
        "",
        "",
        0,
        "",
        "",
        zone,
        "2025-12-20",
    )


def tsv(rows):
    return "".join("\t".join(map(str, row)) + "\n" for row in rows)


@pytest.fixture
def snapshot(tmp_path):
    countries = [
        ("DE", "Germany", 2921044),
        ("IR", "Iran", 130758),
        ("US", "United States", 6252001),
        ("TR", "Turkey", 298795),
        ("SG", "Singapore", 1880251),
        ("XK", "Kosovo", 831053),
    ]
    regions = [
        ("DE", "16", "State of Berlin", 2950157),
        ("DE", "04", "Free and Hanseatic City of Hamburg", 2911297),
        ("DE", "02", "Bavaria", 2951839),
        ("DE", "10", "Schleswig-Holstein", 2838632),
        ("IR", "LONGTOKEN00001", "Tehran", 110791),
        ("US", "CA", "California", 5332921),
        ("TR", "34", "Istanbul", 745042),
        ("TR", "99", "Missing feature", 7777777),
    ]
    places = [
        feature(2950159, "Berlin", "DE", "16", "PPLC", "Europe/Berlin"),
        feature(2950158, "Berlin", "DE", "10", "PPL", "Europe/Berlin"),
        feature(2911298, "Hamburg", "DE", "04", "PPLA", "Europe/Berlin"),
        feature(2867714, "München", "DE", "02", "PPLA", "Europe/Berlin"),
        feature(112931, "Tehrān", "IR", "LONGTOKEN00001", "PPLC", "Asia/Tehran"),
        feature(20000001, "Newtown", "IR", "LONGTOKEN00001"),
        feature(20000002, "Newtown", "IR", "LONGTOKEN00001"),
        feature(20000003, "Newtown", "US", "CA"),
        feature(745044, "Istanbul", "TR", "34", "PPLA", "Europe/Istanbul"),
        feature(20000004, "Unknown region", "TR", "99", zone="Bogus/Timezone"),
        feature(1880252, "Singapore", "SG", "00", "PPLC", "Asia/Singapore"),
        feature(20000005, "Excluded", "XK", ""),
        feature(20000006, "Historic", "US", "CA", "PPLH"),
    ]
    aliases = [
        (1, 112931, "fa", "تهران", 1, "", "", "", "", ""),
        (2, 112931, "fa", "نام دیگر", "", "", "", "", "", ""),
        (3, 112931, "en", "Tehran", 1, "", "", "", "", ""),
        (4, 110791, "fa", "استان تهران", 1, "", "", "", "", ""),
        (5, 112931, "fa", "نام تاریخی", 1, "", "", 1, "", ""),
    ]
    manifest = tmp_path / "manifest.json"

    def write(*, rows=places, date="2026-01-01"):
        info = []
        for code, name, identifier in countries:
            entry = [""] * 19
            entry[0], entry[4], entry[16] = code, name, identifier
            info.append(entry)
        (tmp_path / "countryInfo.txt").write_text("# header\n" + tsv(info), encoding="utf-8")
        (tmp_path / "admin1CodesASCII.txt").write_text(
            tsv((f"{c}.{r}", n, n, i) for c, r, n, i in regions), encoding="utf-8"
        )
        administrative = [
            feature(i, n, c, r, "ADM1", kind="A") for c, r, n, i in regions if i != 7777777
        ]
        with ZipFile(tmp_path / "allCountries.zip", "w") as archive:
            archive.writestr("allCountries.txt", tsv(administrative + rows))
        with ZipFile(tmp_path / "alternateNamesV2.zip", "w") as archive:
            archive.writestr("alternateNamesV2.txt", tsv(aliases))
        files = {}
        for path in tmp_path.iterdir():
            if path != manifest:
                content = path.read_bytes()
                files[path.name] = {
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "url": BASE_URL + path.name,
                }
        manifest.write_text(json.dumps({"files": files, "snapshot_date": date}), encoding="utf-8")
        return tmp_path, manifest

    return write, places


@pytest.fixture
def disposable_catalog(django_db_setup, django_db_blocker):
    # Real country commits are only allowed in the checked, dedicated fixture catalog.
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        for model in (Country, Region, City, UserLocationPreference, GeoNamesImport):
            assert not model.objects.exists()
        try:
            yield
        finally:
            User.objects.filter(email="geonames-test@example.invalid").delete()
            UserLocationPreference.objects.all().delete()
            City.objects.all().delete()
            Region.objects.all().delete()
            Country.objects.all().delete()
            GeoNamesImport.objects.all().delete()


def command(source, *, apply=True):
    directory, manifest = source
    output = StringIO()
    flags = ["--apply", "--expect-database", "serviceflow_test"] if apply else ["--dry-run"]
    call_command(
        "import_geonames",
        "--source-dir",
        str(directory),
        "--manifest",
        str(manifest),
        *flags,
        stdout=output,
    )
    return json.loads(output.getvalue())


@pytest.mark.postgresql
@pytest.mark.parametrize("seed_first", [True, False])
def test_identity_crosswalk_and_cascading_api(disposable_catalog, snapshot, seed_first):
    write, _ = snapshot
    source = write()
    ids = set(DEMO_CITY_IDS.values())
    old_regions = {}
    preference = None
    if seed_first:
        call_command("seed_locations", stdout=StringIO())
        old_regions = dict(
            Region.objects.filter(country_id="DE").values_list("subdivision_suffix", "id")
        )
        user = User.objects.create_user(
            email="geonames-test@example.invalid", email_verified_at=timezone.now()
        )
        preference = UserLocationPreference.objects.create(
            user=user, city_id=DEMO_CITY_IDS[2950159]
        )
        City.objects.filter(pk=preference.city_id).update(is_active=False)
    dry = command(source, apply=False)
    assert not GeoNamesImport.objects.exists()
    assert dry["countries"]["IR"]["cities"] == 3
    report = command(source)
    assert report["countries"]["IR"]["persian"] == 1
    assert report["source_counts"]["excluded_country_codes"] == 1
    assert report["source_counts"]["invalid_timezones"] == 1
    assert report["countries"]["TR"]["coverage"] == "limited"
    assert report["countries"]["SG"]["regionless"] == 1
    assert City.objects.count() == 11
    assert (
        set(City.objects.filter(geonames_id__in=DEMO_CITY_IDS).values_list("id", flat=True)) == ids
    )
    assert set(
        City.objects.filter(region__country_id="DE", name="Berlin").values_list(
            "geonames_id", "region__geonames_admin1"
        )
    ) == {(2950159, "16"), (2950158, "10")}
    if seed_first:
        assert (
            dict(
                Region.objects.filter(
                    country_id="DE", subdivision_suffix__in=old_regions
                ).values_list("subdivision_suffix", "id")
            )
            == old_regions
        )
        preference.refresh_from_db()
        assert preference.city_id == DEMO_CITY_IDS[2950159] and not preference.is_available
    call_command("seed_locations", stdout=StringIO())
    assert City.objects.count() == 11 and Region.objects.filter(country_id="DE").count() == 4
    assert command(source) == report
    assert GeoNamesImport.objects.count() == 1

    client = Client()
    result = client.get(
        "/api/v1/locations/regions/", {"country": "IR", "search": "استان", "lang": "fa"}
    )
    (region,) = result.json()
    assert region["display_name"] == "استان تهران"
    assert region["code"] is None
    search = {"country": "IR", "region_id": region["id"], "search": "تهران", "lang": "fa"}
    result = client.get("/api/v1/locations/cities/", search)
    assert result.json()["results"][0]["display_name"] == "تهران"
    assert client.get("/api/v1/locations/cities/", {**search, "country": "US"}).status_code == 400
    (regionless,) = client.get("/api/v1/locations/cities/", {"country": "SG", "lang": "fa"}).json()[
        "results"
    ]
    assert regionless["region"] is None and regionless["display_name"] == "Singapore"
    assert client.get("/api/v1/locations/cities/", {"search": "newtown"}).json()["count"] == 3


@pytest.mark.postgresql
def test_resume_and_report_missing_without_retiring(disposable_catalog, snapshot, monkeypatch):
    write, rows = snapshot
    source = write()
    publish = geonames_import.publish_country

    def interrupt(cursor, code, *args):
        if code == "IR":
            raise RuntimeError("simulated interruption")
        return publish(cursor, code, *args)

    monkeypatch.setattr(geonames_import, "publish_country", interrupt)
    with pytest.raises(RuntimeError, match="interruption"):
        command(source)
    assert set(Country.objects.values_list("pk", flat=True)) == {"DE"}
    assert GeoNamesImport.objects.get().status == "running"
    monkeypatch.setattr(geonames_import, "publish_country", publish)
    command(source)
    old = City.objects.get(geonames_id=20000001)
    new = write(rows=[row for row in rows if row[0] != old.geonames_id], date="2026-01-02")
    report = command(new)
    assert report["countries"]["IR"]["missing_cities"] == 1
    old.refresh_from_db()
    assert old.is_active and old.is_available


@pytest.mark.postgresql
def test_conflicts_and_corruption_preserve_existing_catalog(disposable_catalog, snapshot):
    write, _ = snapshot
    source = write()
    country = Country.objects.create(code="US", name="Curated US")
    City.objects.create(name="Different city", fallback_country=country, id=DEMO_CITY_IDS[2950159])
    output = StringIO()
    with pytest.raises(CommandError, match="reconciliation"):
        call_command(
            "import_geonames",
            "--source-dir",
            str(source[0]),
            "--manifest",
            str(source[1]),
            "--apply",
            "--expect-database",
            "serviceflow_test",
            stdout=output,
        )
    assert "DE" in json.loads(output.getvalue())["conflicts"]
    assert not Country.objects.filter(pk="DE").exists()
    assert City.objects.get(pk=DEMO_CITY_IDS[2950159]).fallback_country_id == "US"
    with (source[0] / "allCountries.zip").open("ab") as stream:
        stream.write(b"corruption")
    with pytest.raises(CommandError, match="File size mismatch"):
        command(source)
    assert GeoNamesImport.objects.count() == 1


@pytest.mark.postgresql
def test_parent_constraint_guards_catalog(disposable_catalog):
    country = Country.objects.create(code="US", name="United States")
    region = Region.objects.create(country=country, name="State")
    for fields in ({}, {"region": region, "fallback_country": country}):
        with pytest.raises(IntegrityError), transaction.atomic():
            City.objects.create(name="Invalid", **fields)
    city = City.objects.create(name="Valid", fallback_country=country)
    assert city.is_available
    assert city.id != uuid5(NAMESPACE_URL, "https://www.geonames.org/20000001")


def test_manifest_rejects_unapproved_source(snapshot):
    write, _ = snapshot
    _, path = write()
    value = json.loads(path.read_text())
    value["files"]["allCountries.zip"]["url"] = "https://example.invalid/allCountries.zip"
    path.write_text(json.dumps(value))
    with pytest.raises(SourceError, match="Invalid snapshot manifest"):
        read_manifest(path)


def test_file_reader_rejects_unexpected_archive_members(snapshot):
    from apps.locations.geonames_source import source_rows

    write, _ = snapshot
    directory, _ = write()
    archive_path = directory / "allCountries.zip"
    with ZipFile(archive_path, "a") as archive:
        archive.writestr("../unexpected.txt", "extra")
    blob = archive_path.read_bytes()
    entry = {"bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}
    with pytest.raises(SourceError, match="ZIP layout"):
        list(source_rows(directory, archive_path.name, entry, 19))


@pytest.mark.postgresql
def test_geonames_advisory_lock_refuses_competing_import(disposable_catalog, snapshot):
    import psycopg

    write, _ = snapshot
    target = connection.settings_dict
    options = {field.lower(): target[field] for field in ("USER", "PASSWORD", "HOST", "PORT")}
    with psycopg.connect(dbname=target["NAME"], **options) as competing:
        competing.execute("SELECT pg_advisory_lock(%s)", (geonames_import.LOCK_ID,))
        with pytest.raises(CommandError, match="Another GeoNames import is running"):
            command(write())
    assert not Country.objects.exists()
    assert not GeoNamesImport.objects.exists()


@pytest.mark.postgresql
def test_regionless_preference_keeps_country_and_respects_deactivation(disposable_catalog):
    from apps.locations.services import InvalidSelection, set_preference

    country = Country.objects.create(code="SG", name="Singapore")
    city = City.objects.create(name="Singapore", fallback_country=country)
    user = User.objects.create_user(
        email="geonames-test@example.invalid", email_verified_at=timezone.now()
    )
    saved = set_preference(user, city_id=city.id, country="SG")
    assert saved.is_available and saved.city.country.pk == "SG"
    country.is_active = False
    country.save(update_fields=("is_active",))
    saved.refresh_from_db()
    assert not saved.is_available and saved.city_id == city.id
    with pytest.raises(InvalidSelection, match="invalid_location"):
        set_preference(user, city_id=city.id, country="SG")
