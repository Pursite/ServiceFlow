"""Validate the approved Iran dataset and reconcile existing reference identities."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from unicodedata import normalize
from uuid import NAMESPACE_URL, UUID, uuid5

from django.db.models import Q

from .models import (
    City,
    Country,
    GeoNamesImport,
    IranCatalogRelease,
    Region,
    UserLocationPreference,
)
from .selectors import IRAN, IRAN_TIMEZONE, active_cities, normalized_search

VERSION = "v3.1.2"
COMMIT = "a5e784cf9a815f8127fe18114add01d89dcdcd9c"
SOURCE_YEAR = 1404
COUNTS = (31, 1481)
CHECKSUMS = {
    "provinces.json": "01964b1c357eb21b0152382475357b40d3ca08057f08bba1a09b41161ac31a41",
    "cities-filtered.json": "75f4d297a03b8c6a76cdee7c51706bc585495035d5ef1e9d8a115205e5805457",
    "manifest.json": "0e74232858fcaa74f3a9ad5375519842061fb3b271d5b6845b51a7696ed11d03",
    "schema.json": "6edc4fa314c462ccc0868db85b76026f141b4a1038cf2b94842b6f1c2521a140",
}
PROVINCE_FIELDS = {"id", "name", "slug", "tel_prefix"}
CITY_FIELDS = {"id", "name", "slug", "province_id", "county_id", "district_id"}
ADVISORY_LOCK = 2_041_404_312


def digest(value):
    return hashlib.sha256(value).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, default=str).encode())


def read_file(directory, name, checksum=None):
    path = Path(directory) / name
    with path.open("rb") as source:
        raw = source.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError(f"File too large: {name}")
    actual = digest(raw)
    if checksum and checksum != actual:
        raise ValueError(f"Checksum mismatch: {name}")
    return json.loads(raw), actual


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("Invalid geographic display name")
    return normalize("NFC", value.strip())


def identifier(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Invalid geographic source identifier")
    return value


def records(rows, fields, count):
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("Unexpected dataset record count")
    indexed = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("Unexpected upstream data schema")
        key = identifier(row["id"])
        if key in indexed:
            raise ValueError("Duplicate geographic source identifier")
        indexed[key] = row
    return indexed


@dataclass(frozen=True)
class Dataset:
    provinces: dict
    cities: dict
    hashes: dict


def parse(provinces, cities, english, *, counts=COUNTS, hashes=None):
    province_rows = records(provinces, PROVINCE_FIELDS, counts[0])
    city_rows = records(cities, CITY_FIELDS, counts[1])
    if (
        not isinstance(english, dict)
        or not isinstance(english.get("provenance"), str)
        or not english["provenance"].strip()
    ):
        raise ValueError("English name supplement requires provenance")
    for key, rows in (("provinces", province_rows), ("cities", city_rows)):
        names = english.get(key)
        if not isinstance(names, dict) or set(names) != {str(pk) for pk in rows}:
            raise ValueError("English name supplement must cover every source identity")
        for pk, row in rows.items():
            row["name"] = text(row["name"])
            row["name_en"] = text(names[str(pk)])
            text(row["slug"])
    for row in city_rows.values():
        if identifier(row["province_id"]) not in province_rows:
            raise ValueError("City references an unknown province")
        identifier(row["county_id"])
        identifier(row["district_id"])
    return Dataset(province_rows, city_rows, hashes or {})


def load(directory):
    raw = {name: read_file(directory, name, sha) for name, sha in CHECKSUMS.items()}
    english, raw_hash = read_file(directory, "english-names.json")
    hashes = {name: value[1] for name, value in raw.items()} | {"english-names.json": raw_hash}
    return parse(raw["provinces.json"][0], raw["cities-filtered.json"][0], english, hashes=hashes)


def mappings(dataset, previous_ids):
    regions = {
        row.iran_source_id: row for row in Region.objects.filter(iran_source_id__isnull=False)
    }
    region_map = previous_ids.get("provinces", {})
    city_map = previous_ids.get("cities", {})
    if set(region_map) - {str(pk) for pk in dataset.provinces} or set(city_map) - {
        str(pk) for pk in dataset.cities
    }:
        raise ValueError("Crosswalk contains unknown source identifiers")
    for key, previous in region_map.items():
        source = int(key)
        row = Region.objects.get(pk=previous, country_id=IRAN)
        if (
            row.iran_source_id not in (None, source)
            or source in regions
            and regions[source].pk != row.pk
            or normalized_search(row.name_fa or row.name)
            != normalized_search(dataset.provinces[source]["name"])
        ):
            raise ValueError("Province crosswalk disagrees with an existing identity")
        regions[source] = row
    cities = {row.iran_source_id: row for row in City.objects.filter(iran_source_id__isnull=False)}
    for key, previous in city_map.items():
        source = int(key)
        row = City.objects.get(pk=UUID(previous), region__country_id=IRAN)
        target_parent = regions.get(dataset.cities[source]["province_id"])
        if (
            target_parent is None
            or row.region_id != target_parent.pk
            or row.iran_source_id not in (None, source)
            or source in cities
            and cities[source].pk != row.pk
            or normalized_search(row.name_fa or row.name)
            != normalized_search(dataset.cities[source]["name"])
        ):
            raise ValueError("City crosswalk disagrees with the existing province or identity")
        cities[source] = row
    if len(set(row.pk for row in regions.values())) != len(regions) or len(
        set(row.pk for row in cities.values())
    ) != len(cities):
        raise ValueError("Crosswalk assigns one existing identity to several source identities")
    return regions, cities


def database_identity(cursor):
    cursor.execute(
        "SELECT current_database(), session_user, current_user, inet_server_addr(), inet_server_port()"
    )
    return {
        key: str(value)
        for key, value in zip(
            ("database", "session_role", "effective_role", "host", "port"),
            cursor.fetchone(),
            strict=True,
        )
    }


def preflight(cursor, dataset, crosswalk, *, operation, batch_size):
    from apps.tenants.models import BusinessLocation

    regions, cities = mappings(dataset, crosswalk)
    iran = Q(region__country_id=IRAN) | Q(fallback_country_id=IRAN)
    city_ids = {row.pk for key, row in cities.items() if key in dataset.cities}
    region_ids = {row.pk for key, row in regions.items() if key in dataset.provinces}
    preferences = UserLocationPreference.objects.order_by("pk")
    businesses = BusinessLocation.objects.order_by("pk")
    city_total = City.objects.count()
    city_iran = City.objects.filter(iran).count()
    cursor.execute("""
        SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
        FROM pg_constraint WHERE contype = 'f' AND confrelid IN (
            'locations_country'::regclass, 'locations_region'::regclass, 'locations_city'::regclass
        ) ORDER BY 1, 2
    """)
    dependencies = cursor.fetchall()
    report = {
        "target": database_identity(cursor),
        "operation": operation,
        "batch_size": batch_size,
        "dependencies": dependencies,
        "counts": {
            "countries": Country.objects.count(),
            "iran_countries": Country.objects.filter(code=IRAN).count(),
            "regions": Region.objects.count(),
            "iran_regions": Region.objects.filter(country_id=IRAN).count(),
            "cities": city_total,
            "iran_cities": city_iran,
            "foreign_cities": city_total - city_iran,
            "historical_imports": GeoNamesImport.objects.count(),
        },
        "user_preferences": preferences.count(),
        "business_locations": businesses.count(),
        "preferences_requiring_reconfirmation": preferences.exclude(city_id__in=city_ids).count(),
        "businesses_requiring_reconfirmation": businesses.exclude(
            city_id__in=city_ids, region_id__in=region_ids
        ).count(),
        "reference_set_fingerprint": fingerprint(
            {
                "preferences": list(preferences.values_list("pk", "city_id")),
                "business_locations": list(
                    businesses.values_list("pk", "region_id", "city_id", "fallback_country_id")
                ),
            }
        ),
        "current_release": IranCatalogRelease.objects.filter(is_current=True)
        .values_list("pk", flat=True)
        .first(),
        "source_files": dataset.hashes,
        "crosswalk": fingerprint(crosswalk),
        "preserved_provinces": len(region_ids),
        "preserved_cities": len(city_ids),
    }
    report["approval_fingerprint"] = fingerprint(report)
    return report


def publish(dataset, crosswalk):
    regions, cities = mappings(dataset, crosswalk)
    release = fingerprint(dataset.hashes)
    if IranCatalogRelease.objects.filter(pk=release, is_current=True).exists():
        return False
    country, _ = Country.objects.update_or_create(
        code=IRAN,
        defaults={
            "name": "Iran",
            "name_en": "Iran",
            "name_fa": "ایران",
            "is_active": True,
            "coverage": Country.Coverage.IMPORTED,
        },
    )
    Region.objects.filter(iran_source_id__isnull=False).exclude(
        iran_source_id__in=dataset.provinces
    ).update(is_active=False)
    City.objects.filter(iran_source_id__isnull=False).exclude(
        iran_source_id__in=dataset.cities
    ).update(is_active=False)
    for key, data in dataset.provinces.items():
        row = regions.get(key) or Region(country=country)
        row.iran_source_id = key
        row.name = row.name_fa = data["name"]
        row.name_en = data["name_en"]
        row.is_active = True
        row.save()
        regions[key] = row
    for key, data in dataset.cities.items():
        row = cities.get(key) or City(id=uuid5(NAMESPACE_URL, f"serviceflow:iran:city:{key}"))
        row.iran_source_id = key
        row.iran_county_id, row.iran_district_id = data["county_id"], data["district_id"]
        row.name = row.name_fa = data["name"]
        row.name_en = data["name_en"]
        row.region, row.fallback_country = regions[data["province_id"]], None
        row.is_active, row.timezone = True, IRAN_TIMEZONE
        row.save()
    Country.objects.exclude(code=IRAN).filter(is_active=True).update(is_active=False)
    if active_cities().count() != len(dataset.cities):
        raise ValueError("Catalog verification failed; publication rolled back")
    IranCatalogRelease.objects.filter(is_current=True).update(is_current=False)
    IranCatalogRelease.objects.update_or_create(
        fingerprint=release,
        defaults={
            "version": VERSION,
            "source_year": SOURCE_YEAR,
            "files": dataset.hashes,
            "is_current": True,
        },
    )
    return True


def prune(batch_size):
    from apps.tenants.models import BusinessLocation

    legacy = (
        City.objects.exclude(pk__in=active_cities().values("pk"))
        .exclude(pk__in=BusinessLocation.objects.values("city_id"))
        .exclude(pk__in=UserLocationPreference.objects.values("city_id"))
    )
    removed = City.objects.filter(
        pk__in=list(legacy.order_by("pk").values_list("pk", flat=True)[:batch_size])
    ).delete()[0]
    if removed == batch_size:
        return {"cities_removed": removed, "regions_removed": 0, "countries_removed": 0}
    regions = Region.objects.exclude(iran_source_id__isnull=False, is_active=True).filter(
        cities__isnull=True, businesslocation__isnull=True
    )
    region_ids = list(regions.order_by("pk").values_list("pk", flat=True)[:batch_size])
    removed_regions = Region.objects.filter(pk__in=region_ids).delete()[0]
    countries = Country.objects.exclude(code=IRAN).filter(
        regions__isnull=True, regionless_cities__isnull=True, businesslocation__isnull=True
    )
    country_ids = list(countries.order_by("pk").values_list("pk", flat=True)[:batch_size])
    removed_countries = Country.objects.filter(pk__in=country_ids).delete()[0]
    return {
        "cities_removed": removed,
        "regions_removed": removed_regions,
        "countries_removed": removed_countries,
    }
