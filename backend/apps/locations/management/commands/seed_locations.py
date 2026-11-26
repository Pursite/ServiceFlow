import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ...geonames_source import DEMO_CITY_IDS, DEMO_CROSSWALK
from ...models import City, Country, Region

DATASET = Path(__file__).resolve().parents[2] / "data" / "demo_locations.json"


def unique_items(pairs):
    items = {}
    for key, value in pairs:
        if key in items:
            raise ValueError("Duplicate location dataset key.")
        items[key] = value
    return items


def rows(document, section, fields):
    entries = document[section]
    if not isinstance(entries, list):
        raise ValueError("Each location section must be a list.")
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != fields:
            raise ValueError("Unexpected location record fields.")
        for key, value in entry.items():
            if key == "timezone" and value is None:
                continue
            if not isinstance(value, str) or not value or value != value.strip():
                raise ValueError("Invalid location field value.")
        yield entry


def read_dataset(path):
    """Validate the bundled data without querying the database."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_items)
        if not isinstance(document, dict) or document.keys() != {"countries", "regions", "cities"}:
            raise ValueError("Unexpected location dataset sections.")

        countries = unique_items(
            (row["code"], Country(**row)) for row in rows(document, "countries", {"code", "name"})
        )
        for country in countries.values():
            country.full_clean(validate_unique=False, validate_constraints=False)

        regions = {}
        for row in rows(document, "regions", {"code", "name"}):
            code = row["code"]
            country, _, suffix = code.partition("-")
            if code in regions or country not in countries or not suffix:
                raise ValueError("Invalid or duplicate region identity.")
            region = Region(country_id=country, subdivision_suffix=suffix, name=row["name"])
            region.full_clean(
                exclude={"country"}, validate_unique=False, validate_constraints=False
            )
            regions[code] = region

        cities = {}
        for row in rows(document, "cities", {"source_id", "region", "name", "timezone"}):
            if row["region"] not in regions or not re.fullmatch(r"Q[1-9][0-9]*", row["source_id"]):
                raise ValueError("Invalid city source or region.")
            city_id = uuid5(NAMESPACE_URL, f"https://www.wikidata.org/entity/{row['source_id']}")
            if city_id in cities:
                raise ValueError("Duplicate city dataset identity.")
            city = City(id=city_id, name=row["name"], timezone=row["timezone"])
            city.full_clean(exclude={"region"}, validate_unique=False, validate_constraints=False)
            cities[city_id] = (city, row["region"])
    except KeyError, OSError, ValidationError, ValueError:
        raise CommandError("The bundled location dataset is invalid or unreadable.") from None
    return countries, regions, cities


def ensure_record(model, lookup, values, *, source_identity=None):
    record, created = model.objects.get_or_create(**lookup, defaults=values)
    source_match = source_identity and all(
        getattr(record, field) == value for field, value in source_identity.items()
    )
    if not source_match and any(getattr(record, field) != value for field, value in values.items()):
        raise CommandError(
            f"Existing {model._meta.verbose_name} conflicts with the location dataset."
        )
    return record, created


class Command(BaseCommand):
    help = "Insert the bundled location demonstration data without updating existing records."

    def handle(self, *args, **options):
        countries, regions, cities = read_dataset(DATASET)
        region_sources = {
            f"DE-{suffix}": {"geonames_id": source_id, "geonames_admin1": token}
            for suffix, token, source_id, _, _ in DEMO_CROSSWALK
        }
        city_sources = {city_id: source_id for source_id, city_id in DEMO_CITY_IDS.items()}
        with transaction.atomic():
            created_countries = sum(
                ensure_record(
                    Country,
                    {"code": country.code},
                    {"name": country.name},
                    source_identity={"geonames_id": 2921044} if country.code == "DE" else None,
                )[1]
                for country in countries.values()
            )
            saved_regions = {}
            created_regions = 0
            for code, region in regions.items():
                saved_regions[code], created = ensure_record(
                    Region,
                    {
                        "country_id": region.country_id,
                        "subdivision_suffix": region.subdivision_suffix,
                    },
                    {"name": region.name},
                    source_identity=region_sources.get(code),
                )
                created_regions += created
            created_cities = sum(
                ensure_record(
                    City,
                    {"id": city.id},
                    {
                        "region_id": saved_regions[code].pk,
                        "name": city.name,
                        "timezone": city.timezone,
                    },
                    source_identity={
                        "geonames_id": city_sources[city.id],
                        "region_id": saved_regions[code].pk,
                    }
                    if city.id in city_sources
                    else None,
                )[1]
                for city, code in cities.values()
            )
        self.stdout.write(
            f"Created {created_countries} countries, {created_regions} regions, and {created_cities} cities."
        )
