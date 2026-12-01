import json
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ValidationError

from .models import (
    MEDICAL_CATEGORY,
    BusinessCategory,
    MedicalDiscipline,
    Profession,
    ServiceTemplate,
)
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
        allowed.update({DURATION, "is_medical_appointment"})
    if model is Profession:
        allowed.add("medical_discipline")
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
        if "is_medical_appointment" in row:
            if row["is_medical_appointment"] is not True:
                raise InvalidDataset("Expected a medical appointment marker.")
            values["is_medical_appointment"] = True

    if model is Profession and "medical_discipline" in row:
        if row["medical_discipline"] not in MedicalDiscipline.values:
            raise InvalidDataset("Invalid medical discipline.")
        values["medical_discipline"] = row["medical_discipline"]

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
    medical = dataset[BusinessCategory].get(MEDICAL_CATEGORY)
    disciplines = {
        slug
        for slug, entry in dataset[Profession].items()
        if entry.values.get("medical_discipline")
    }
    if (set(medical.links["professions"]) if medical else set()) != disciplines:
        raise InvalidDataset("Medical specialty links must match the classified professions.")
    for entry in dataset[ServiceTemplate].values():
        is_medical = MEDICAL_CATEGORY in entry.links["business_categories"]
        if is_medical != entry.values.get("is_medical_appointment", False):
            raise InvalidDataset(
                "Medical templates must be marked and linked to the medical category."
            )
        linked = set(entry.links["professions"])
        if is_medical and (
            entry.links["business_categories"] != (MEDICAL_CATEGORY,)
            or linked - disciplines
            or entry.values[DURATION] is not None
        ):
            raise InvalidDataset("Invalid medical appointment template.")
        if not is_medical and linked & disciplines:
            raise InvalidDataset("Nonmedical templates cannot link medical specialties.")
    return dataset
