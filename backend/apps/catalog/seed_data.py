import json
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ValidationError

from .models import BusinessCategory, Profession, ServiceTemplate
from .text import normalized_text

DATASET = Path(__file__).with_name("data") / "starter_catalog.json"
SECTIONS = {
    ServiceTemplate: (
        "service_templates",
        {"business_categories": BusinessCategory, "professions": Profession},
    ),
    BusinessCategory: ("business_categories", {"professions": Profession}),
    Profession: ("professions", {}),
}
REQUIRED_FIELDS = {"slug", "name", "name_fa", "sort_order", "is_active"}
OPTIONAL_TEXT = ("description", "description_fa")
DURATION = "suggested_duration_minutes"


class InvalidDataset(ValueError):
    pass


@dataclass(frozen=True)
class SeedEntry:
    values: dict
    links: dict


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidDataset("Duplicate JSON key in the catalog dataset.")
        result[key] = value
    return result


def validate_entry(model, row, relationship_fields):
    required = REQUIRED_FIELDS | relationship_fields.keys()
    allowed = required | set(OPTIONAL_TEXT)
    if model is ServiceTemplate:
        allowed.add(DURATION)
    if not isinstance(row, dict) or not required <= row.keys() <= allowed:
        raise InvalidDataset("Missing or unexpected record fields.")
    if row["is_active"] is not True or type(row["sort_order"]) is not int:
        raise InvalidDataset("Expected active status and integer sort order.")

    values = {key: row[key] for key in REQUIRED_FIELDS}
    for field in ("slug", "name", "name_fa", *OPTIONAL_TEXT):
        text = row.get(field, "")
        if not isinstance(text, str):
            raise InvalidDataset(f"Expected text in {field}.")
        if field != "slug":
            values[field] = normalized_text(text, multiline=field in OPTIONAL_TEXT)
    if not values["name_fa"]:
        raise InvalidDataset("A Persian name is required.")
    if model is ServiceTemplate:
        duration = row.get(DURATION)
        if duration is not None and type(duration) is not int:
            raise InvalidDataset("Expected an integer or null for suggested duration.")
        values[DURATION] = duration

    links = {}
    for field in relationship_fields:
        slugs = row[field]
        if not isinstance(slugs, list) or any(not isinstance(slug, str) for slug in slugs):
            raise InvalidDataset(f"Expected a list of slugs in {field}.")
        if len(set(slugs)) != len(slugs):
            raise InvalidDataset(f"Duplicate links in {field}.")
        if model is ServiceTemplate and not slugs:
            raise InvalidDataset(f"Supply at least one link in {field}.")
        links[field] = tuple(slugs)
    try:
        model(**values).full_clean(validate_unique=False, validate_constraints=False)
    except ValidationError as error:
        fields = ", ".join(sorted(error.message_dict))
        raise InvalidDataset(f"Invalid fields: {fields}.") from None
    return SeedEntry(values, links)


def read_dataset(path):
    try:
        document = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except InvalidDataset:
        raise
    except OSError, ValueError, RecursionError:
        raise InvalidDataset("The bundled catalog dataset is unreadable or malformed.") from None
    if not isinstance(document, dict) or document.keys() != {name for name, _ in SECTIONS.values()}:
        raise InvalidDataset("Unexpected catalog dataset sections.")

    dataset = {}
    for model, (name, relationships) in SECTIONS.items():
        rows = document[name]
        if not isinstance(rows, list) or not rows:
            raise InvalidDataset(f"Expected a nonempty list in {name}.")
        entries = dataset[model] = {}
        names = set()
        for index, row in enumerate(rows, start=1):
            try:
                entry = validate_entry(model, row, relationships)
                slug = entry.values["slug"]
                if slug in entries:
                    raise InvalidDataset(f"Duplicate slug {slug}.")
                if model is ServiceTemplate:
                    name_key = entry.values["name"].casefold()
                    if name_key in names:
                        raise InvalidDataset("Duplicate canonical service template name.")
                    names.add(name_key)
                entries[slug] = entry
            except InvalidDataset as error:
                raise InvalidDataset(f"{name} record {index}: {error}") from None

    for model, entries in dataset.items():
        name, relationships = SECTIONS[model]
        for slug, entry in entries.items():
            for field, slugs in entry.links.items():
                if set(slugs) - dataset[relationships[field]].keys():
                    raise InvalidDataset(f"{name} {slug} has unknown links in {field}.")
    return dataset
