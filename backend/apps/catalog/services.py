from dataclasses import dataclass

from django.db import IntegrityError, transaction

from .models import TEMPLATE_NAME_CONSTRAINT, ServiceTemplate
from .seed_data import SECTIONS


class SeedConflict(Exception):
    def __init__(self, conflicts):
        self.conflicts = conflicts
        super().__init__(f"{len(conflicts)} catalog conflict(s). No changes were committed.")


@dataclass(frozen=True)
class SeedResult:
    created: dict
    unchanged: dict
    links_created: dict


@transaction.atomic
def initialize_catalog(dataset):
    records = {}
    conflicts = []
    created = dict.fromkeys(SECTIONS, 0)
    unchanged = dict.fromkeys(SECTIONS, 0)
    links_created = {}

    for model, (section, _) in SECTIONS.items():
        for slug, entry in sorted(dataset[model].items()):
            defaults = {field: value for field, value in entry.values.items() if field != "slug"}
            try:
                record, inserted = model.objects.select_for_update(no_key=True).get_or_create(
                    slug=slug, defaults=defaults
                )
            except IntegrityError as error:
                constraint = getattr(
                    getattr(error.__cause__, "diag", None), "constraint_name", None
                )
                if model is not ServiceTemplate or constraint != TEMPLATE_NAME_CONSTRAINT:
                    raise
                conflicts.append(f"{section} {slug}: canonical name belongs to another slug")
                continue
            records[model, slug] = record, inserted
            if inserted:
                created[model] += 1
                continue
            unchanged[model] += 1
            differences = [
                field
                for field, value in sorted(defaults.items())
                if field != "is_active" and getattr(record, field) != value
            ]
            if differences:
                conflicts.append(f"{section} {slug}: differing fields {', '.join(differences)}")

    for (model, slug), (record, inserted) in records.items():
        if inserted:
            continue
        for field, expected in dataset[model][slug].links.items():
            if not expected:
                continue
            present = set(getattr(record, field).values_list("slug", flat=True))
            if missing := sorted(set(expected) - present):
                section, _ = SECTIONS[model]
                conflicts.append(f"{section} {slug}: missing {field} links {', '.join(missing)}")
    if conflicts:
        raise SeedConflict(conflicts)

    for (model, slug), (record, inserted) in records.items():
        if not inserted:
            continue
        section, relationships = SECTIONS[model]
        for field, slugs in dataset[model][slug].links.items():
            if slugs:
                getattr(record, field).add(
                    *(records[relationships[field], target][0] for target in slugs)
                )
                key = f"{section}.{field}"
                links_created[key] = links_created.get(key, 0) + len(slugs)
    return SeedResult(created, unchanged, links_created)
