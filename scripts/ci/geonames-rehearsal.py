"""Checks used only by the guarded, manually dispatched GeoNames rehearsal."""

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

BASE_URL = "https://download.geonames.org/export/dump/"
FILES = ("countryInfo.txt", "admin1CodesASCII.txt", "allCountries.zip", "alternateNamesV2.zip")
GERMAN_REGIONS = {"BE", "BY", "HH"}
DEMO_EMAIL = "locations-upgrade-rehearsal@example.invalid"


def resources(directory):
    disks = {str(path): shutil.disk_usage(path).free for path in (directory, Path("/"))}
    if min(disks.values()) < 8 * 1024**3:
        raise SystemExit("GeoNames rehearsal needs at least 8 GiB of free disk space.")
    memory = next(
        int(line.split()[1])
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemAvailable:")
    )
    if memory < 4 * 1024**2:
        raise SystemExit("GeoNames rehearsal needs at least 4 GiB of available memory.")
    print(f"Available disk bytes: {disks}. Available memory KiB: {memory}. CPUs: {os.cpu_count()}.")


def manifest(directory):
    files = {}
    days = set()
    from email.utils import parsedate_to_datetime

    for name in FILES:
        path = directory / name
        with path.open("rb") as stream:
            files[name] = {
                "bytes": path.stat().st_size,
                "url": BASE_URL + name,
                "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
            }
        if name != "countryInfo.txt":
            stamps = [
                line.split(":", 1)[1].strip()
                for line in (directory / f"{name}.headers").read_text().splitlines()
                if line.lower().startswith("last-modified:")
            ]
            if not stamps:
                raise SystemExit(f"Missing source revision date for {name}.")
            days.add(parsedate_to_datetime(stamps[-1]).date().isoformat())
    if len(days) != 1:
        raise SystemExit(
            "GeoNames files came from different export days. Retry after the export finishes."
        )
    (directory / "manifest.json").write_text(
        json.dumps({"snapshot_date": days.pop(), "files": files})
    )


def django_setup():
    import django
    from django.db import connection

    django.setup()
    if (
        os.getenv("GITHUB_ACTIONS") != "true"
        or not os.getenv("CI_POSTGRES_CONTAINER", "").startswith("serviceflow-ci-")
        or connection.settings_dict["NAME"] != "serviceflow_test"
    ):
        raise SystemExit("Rehearsal requires the verified, disposable CI database.")
    return connection


def legacy_fixture(directory):
    from django.contrib.auth.hashers import make_password
    from django.db.migrations.loader import MigrationLoader
    from django.utils import timezone

    connection = django_setup()
    from apps.locations.geonames_source import DEMO_CITY_IDS, DEMO_CROSSWALK

    apps = MigrationLoader(connection).project_state([("locations", "0001_initial")]).apps
    country = apps.get_model("locations", "Country").objects.create(code="DE", name="Germany")
    names = {"BE": "Berlin", "BY": "Munich", "HH": "Hamburg"}
    regions = {}
    for suffix, _, _, source_id, _ in DEMO_CROSSWALK:
        region = apps.get_model("locations", "Region").objects.create(
            country=country,
            subdivision_suffix=suffix,
            name="Bavaria" if suffix == "BY" else names[suffix],
        )
        regions[suffix] = region.pk
        apps.get_model("locations", "City").objects.create(
            id=DEMO_CITY_IDS[source_id],
            name=names[suffix],
            region=region,
            timezone="Europe/Berlin",
        )
    user = apps.get_model("accounts", "User").objects.create(
        username="locations-upgrade-rehearsal",
        email=DEMO_EMAIL,
        email_verified_at=timezone.now(),
        password=make_password(None),
    )
    saved = apps.get_model("locations", "UserLocationPreference").objects.create(
        user_id=user.pk,
        city_id=DEMO_CITY_IDS[2950159],
    )
    (directory / "legacy-identities.json").write_text(
        json.dumps(
            {
                "regions": regions,
                "preference": saved.pk,
                "updated_at": saved.updated_at.isoformat(),
                "city": str(saved.city_id),
            }
        )
    )


def check_identity(directory):
    from django.db import transaction
    from django.db.migrations.loader import MigrationLoader

    connection = django_setup()
    from apps.locations.geonames_source import DEMO_CITY_IDS
    from apps.locations.models import City, Region, UserLocationPreference

    legacy = json.loads((directory / "legacy-identities.json").read_text())
    saved = UserLocationPreference.objects.get(pk=legacy["preference"], user__email=DEMO_EMAIL)
    assert (
        str(saved.city_id) == legacy["city"]
        and saved.updated_at.isoformat() == legacy["updated_at"]
    )
    regions = dict(
        Region.objects.filter(country_id="DE", subdivision_suffix__in=GERMAN_REGIONS).values_list(
            "subdivision_suffix", "id"
        )
    )
    assert regions == legacy["regions"]
    assert City.objects.filter(pk__in=DEMO_CITY_IDS.values()).count() == 3

    apps = MigrationLoader(connection).project_state([("locations", "0001_initial")]).apps
    with transaction.atomic():
        country = apps.get_model("locations", "Country").objects.create(
            code="ZZ", name="Legacy insert"
        )
        region = apps.get_model("locations", "Region").objects.create(
            country=country, name="Legacy region"
        )
        apps.get_model("locations", "City").objects.create(region=region, name="Legacy city")
        transaction.set_rollback(True)


def check_import(directory):
    from django.db.models import Count, Q

    connection = django_setup()
    from apps.locations.geonames_source import DEMO_CITY_IDS
    from apps.locations.models import City, Country, Region
    from apps.locations.selectors import active_regions, search_cities

    reports = [json.loads((directory / path).read_text()) for path in ("first.json", "second.json")]
    assert reports[0] == reports[1] and not reports[0]["conflicts"]
    check_identity(directory)
    assert City.objects.filter(geonames_id__in=DEMO_CITY_IDS).count() == 3
    expected = {
        "IR": ("26", "28", "07"),
        "DE": ("16", "02", "13"),
        "TR": ("34", "68", "35"),
        "US": ("CA", "NY", "TX"),
    }
    with connection.cursor() as cursor:
        cursor.execute(
            "ANALYZE locations_city; ANALYZE locations_country; ANALYZE locations_region"
        )
    for country, tokens in expected.items():
        assert reports[0]["countries"][country]["cities"] > 0
        for token in tokens:
            region = active_regions(country).filter(geonames_admin1=token).first()
            assert region and search_cities(country=country, region_id=region.id).exists(), (
                f"Unverified cascading lookup: {country} {token}"
            )
        print(f"{country} coverage: {reports[0]['countries'][country]}")
    assert search_cities(country="IR", search="تهران").filter(name_fa__isnull=False).exists()
    print(
        "Worldwide stored coverage:",
        {
            "countries": Country.objects.filter(geonames_import__isnull=False).count(),
            "regions": Region.objects.filter(geonames_id__isnull=False).count(),
            **City.objects.filter(geonames_id__isnull=False).aggregate(
                cities=Count("pk"),
                english=Count("name_en"),
                persian=Count("name_fa"),
                regionless=Count("pk", filter=Q(region__isnull=True)),
            ),
        },
    )
    print("Source rows and exclusions:", reports[0]["source_counts"])
    for filters in (
        {"country": "IR", "search": "تهران"},
        {"country": "DE", "search": "ber"},
        {"search": "springfield"},
        {"search": "te"},
    ):
        (plan,) = json.loads(
            search_cities(**filters)[:25].explain(analyze=True, buffers=True, format="json")
        )
        print(f"Search plan {filters}: {json.dumps(plan, ensure_ascii=False)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=("resources", "manifest", "legacy-fixture", "check-identity", "check-import"),
    )
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    {
        "resources": resources,
        "manifest": manifest,
        "legacy-fixture": legacy_fixture,
        "check-identity": check_identity,
        "check-import": check_import,
    }[args.mode](args.directory)


if __name__ == "__main__":
    main()
