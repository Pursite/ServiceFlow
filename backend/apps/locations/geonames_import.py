"""Stage a verified snapshot, then replace source-managed fields country by country."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from django.db import connection, transaction
from django.utils import timezone

from .geonames_source import (
    DATA_DIR,
    DEMO_CITY_IDS,
    DEMO_CROSSWALK,
    NAME_ARCHIVE,
    PLACE_CODES,
    SourceError,
    admin_token,
    name_text,
    positive_id,
    source_rows,
    source_timezone,
)
from .models import Country, GeoNamesImport, Region

LOCK_ID = 829416813929
POLICY_VERSION = 1
CREATE_STAGE = """
CREATE TEMP TABLE geonames_places (
  source_id bigint PRIMARY KEY, uuid uuid UNIQUE NOT NULL,
  country varchar(2) NOT NULL, admin1 varchar(20), name varchar(200) NOT NULL,
  tz varchar(64), name_en varchar(400), name_fa varchar(400)
);
CREATE TEMP TABLE geonames_aliases (
  source_id bigint NOT NULL, language varchar(2) NOT NULL, alias_id bigint NOT NULL,
  name varchar(400) NOT NULL, preferred boolean NOT NULL
);
CREATE TEMP TABLE geonames_region_map (token varchar(20) PRIMARY KEY, region_id bigint NOT NULL);
"""
DROP_STAGE = """
DROP TABLE IF EXISTS pg_temp.geonames_places, pg_temp.geonames_aliases, pg_temp.geonames_region_map;
"""
PUBLISH_CITIES = """
INSERT INTO locations_city AS live
(id, geonames_id, name, timezone, is_active, source_managed, region_id,
 fallback_country_id, name_en, name_fa)
SELECT p.uuid, p.source_id, p.name, p.tz, true, true, r.region_id,
       CASE WHEN r.region_id IS NULL THEN p.country ELSE NULL END, p.name_en, p.name_fa
FROM pg_temp.geonames_places p
LEFT JOIN pg_temp.geonames_region_map r ON r.token = p.admin1
WHERE p.country = %s
ORDER BY p.uuid
ON CONFLICT (id) DO UPDATE SET
    geonames_id = EXCLUDED.geonames_id,
    name = CASE WHEN live.source_managed THEN EXCLUDED.name ELSE live.name END,
    timezone = CASE WHEN live.source_managed THEN EXCLUDED.timezone ELSE live.timezone END,
    region_id = CASE WHEN live.source_managed THEN EXCLUDED.region_id ELSE live.region_id END,
    fallback_country_id = CASE WHEN live.source_managed THEN EXCLUDED.fallback_country_id ELSE live.fallback_country_id END,
    name_en = CASE WHEN live.source_managed AND %s THEN EXCLUDED.name_en ELSE COALESCE(live.name_en, EXCLUDED.name_en) END,
    name_fa = CASE WHEN live.source_managed AND %s THEN EXCLUDED.name_fa ELSE COALESCE(live.name_fa, EXCLUDED.name_fa) END
WHERE live.geonames_id IS NULL OR (
    live.source_managed AND (live.name, live.timezone, live.region_id, live.fallback_country_id)
    IS DISTINCT FROM (EXCLUDED.name, EXCLUDED.timezone, EXCLUDED.region_id, EXCLUDED.fallback_country_id)
) OR (live.name_en, live.name_fa) IS DISTINCT FROM (
    CASE WHEN live.source_managed AND %s THEN EXCLUDED.name_en ELSE COALESCE(live.name_en, EXCLUDED.name_en) END,
    CASE WHEN live.source_managed AND %s THEN EXCLUDED.name_fa ELSE COALESCE(live.name_fa, EXCLUDED.name_fa) END
)
"""
CITY_CONFLICTS = """
SELECT count(*), (array_agg(source_id ORDER BY source_id))[1:20] FROM (
    SELECT p.source_id
    FROM pg_temp.geonames_places p
    JOIN locations_city live ON live.geonames_id = p.source_id
    LEFT JOIN locations_region region ON region.id = live.region_id
    WHERE p.country = %s AND (
        live.id <> p.uuid OR COALESCE(region.country_id, live.fallback_country_id) <> p.country
    )
    UNION
    SELECT p.source_id
    FROM pg_temp.geonames_places p
    JOIN locations_city live ON live.id = p.uuid
    LEFT JOIN locations_region region ON region.id = live.region_id
    LEFT JOIN pg_temp.geonames_region_map mapped ON mapped.token = p.admin1
    WHERE p.country = %s AND (
        (live.geonames_id IS NOT NULL AND live.geonames_id <> p.source_id)
        OR COALESCE(region.country_id, live.fallback_country_id) <> p.country
        OR (live.geonames_id IS NULL AND (NOT p.source_id = ANY(%s)
            OR region.id IS NULL OR region.id IS DISTINCT FROM mapped.region_id))
    )
    UNION
    SELECT p.source_id
    FROM locations_city live
    LEFT JOIN locations_region region ON region.id = live.region_id
    JOIN pg_temp.geonames_places p ON UPPER(live.name) IN (UPPER(p.name), UPPER(p.name_en), UPPER(p.name_fa))
    WHERE live.geonames_id IS NULL AND p.country = %s
      AND COALESCE(region.country_id, live.fallback_country_id) = p.country
      AND live.id <> p.uuid
      -- A verified demo binding remains unambiguous when another place shares its name.
      AND NOT EXISTS (
        SELECT 1 FROM pg_temp.geonames_places matched
        JOIN pg_temp.geonames_region_map mapped ON mapped.token = matched.admin1
        WHERE matched.uuid = live.id AND matched.country = p.country
          AND mapped.region_id = live.region_id AND matched.source_id = ANY(%s)
      )
) conflicts
"""


class ImportConflict(ValueError):
    pass


def parse_countries(rows, reasons):
    allowed = set((DATA_DIR / "iso_alpha2.txt").read_text(encoding="ascii").splitlines())
    result = {}
    for row in rows:
        code = row[0]
        if code not in allowed:
            reasons["excluded_country_codes"] += 1
            reasons[
                f"country_code_{code}"
                if code.isascii() and len(code) == 2 and code.isalpha()
                else "invalid_country_code"
            ] += 1
            continue
        if code in result:
            raise SourceError("Duplicate country code.")
        external = None if row[16] in ("", "0") else positive_id(row[16])
        result[code] = (name_text(row[4], 150), external)
    if not result:
        raise SourceError("No ISO-compatible countries in the snapshot.")
    identifiers = [pk for _, pk in result.values() if pk is not None]
    if len(set(identifiers)) != len(identifiers):
        raise SourceError("Duplicate Country GeoNames identity.")
    return result


def parse_regions(rows, countries, reasons):
    result = {}
    keys = set()
    for combined, name, _, raw_id in rows:
        country, _, token = combined.partition(".")
        if country not in countries:
            reasons["region_excluded_country"] += 1
            continue
        token = admin_token(token)
        source_id = positive_id(raw_id)
        if source_id in result or (country, token) in keys:
            raise SourceError("Duplicate GeoNames admin1 identity.")
        result[source_id] = (country, token, name_text(name, 200))
        keys.add((country, token))
    return result


def stage_places(cursor, rows, countries, regions, reasons, rejected_places):
    verified_regions = set()
    demo_tokens = {city_id: token for _, token, _, city_id, _ in DEMO_CROSSWALK}
    with cursor.cursor.copy(
        "COPY pg_temp.geonames_places (source_id, uuid, country, admin1, name, tz) FROM STDIN"
    ) as stream:
        for row in rows:
            reasons["feature_rows"] += 1
            feature_class, feature, country, token = row[6], row[7], row[8], row[10]
            if feature_class == "A" and feature == "ADM1":
                external = positive_id(row[0])
                if external in regions and regions[external][:2] == (country, token):
                    verified_regions.add(external)
            if feature_class != "P":
                reasons["non_populated"] += 1
                continue
            if feature not in PLACE_CODES:
                code = (
                    feature
                    if feature.isascii() and feature.isalnum() and len(feature) <= 10
                    else "other"
                )
                reasons[f"excluded_feature_{code}"] += 1
                continue
            if country not in countries:
                reasons["place_excluded_country"] += 1
                continue
            source_id = positive_id(row[0])
            # GeoNames uses 00 when no specific subdivision is known.
            token = admin_token(token) if token not in ("", "00") else None
            if source_id in demo_tokens and (country, token) != ("DE", demo_tokens[source_id]):
                raise SourceError("German demo city crosswalk failed source verification.")
            tz = source_timezone(row[17])
            if row[17] and tz is None:
                reasons["invalid_timezones"] += 1
            city_uuid = DEMO_CITY_IDS.get(source_id)
            if city_uuid is None:
                city_uuid = uuid5(NAMESPACE_URL, f"https://www.geonames.org/{source_id}")
            try:
                name = name_text(row[1], 200)
            except SourceError:
                try:
                    name = name_text(row[2], 200)
                except SourceError:
                    reasons["invalid_place_names"] += 1
                    rejected_places[country] += 1
                    continue
                reasons["ascii_name_fallbacks"] += 1
            stream.write_row((source_id, city_uuid, country, token, name, tz))
            reasons["candidate_cities"] += 1
    cursor.execute("CREATE INDEX ON pg_temp.geonames_places (country)")
    cursor.execute("ANALYZE pg_temp.geonames_places")
    return verified_regions


def current_alias(start, end, snapshot):
    bound = snapshot.isoformat()
    # Partial dates in the export are year or year-month. Reject other qualifiers.
    for value in (start, end):
        if value and not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?", value):
            return False
    return (not start or start <= bound[: len(start)]) and (not end or end >= bound[: len(end)])


def stage_aliases(cursor, rows, snapshot, reasons):
    with cursor.cursor.copy("COPY pg_temp.geonames_aliases FROM STDIN") as stream:
        for row in rows:
            if row[2] not in {"en", "fa"} or row[6] == "1" or row[7] == "1":
                continue
            if not current_alias(row[8], row[9], snapshot):
                reasons["excluded_alias_period"] += 1
                continue
            try:
                name = name_text(row[3], 400)
            except SourceError:
                reasons["invalid_alias_names"] += 1
                continue
            stream.write_row(
                (
                    positive_id(row[1]),
                    row[2],
                    positive_id(row[0]),
                    name,
                    row[4] == "1",
                )
            )
    cursor.execute("""
        CREATE TEMP TABLE geonames_best_names AS
        SELECT DISTINCT ON (source_id, language) source_id, language, name
        FROM pg_temp.geonames_aliases
        ORDER BY source_id, language, preferred DESC, alias_id;
        CREATE UNIQUE INDEX ON pg_temp.geonames_best_names (source_id, language);
        ANALYZE pg_temp.geonames_best_names;
        UPDATE pg_temp.geonames_places AS place SET name_en = best.name
            FROM pg_temp.geonames_best_names best
            WHERE best.source_id = place.source_id AND best.language = 'en';
        UPDATE pg_temp.geonames_places AS place SET name_fa = best.name
            FROM pg_temp.geonames_best_names best
            WHERE best.source_id = place.source_id AND best.language = 'fa';
    """)


def small_names(cursor, source_id, with_aliases):
    if source_id is None or not with_aliases:
        return {}
    cursor.execute(
        "SELECT language, name FROM pg_temp.geonames_best_names WHERE source_id = %s", (source_id,)
    )
    return {f"name_{lang}": name for lang, name in cursor.fetchall()}


def update_fields(instance, values, *, dry_run):
    changed = []
    for field, value in values.items():
        if getattr(instance, field) != value:
            setattr(instance, field, value)
            changed.append(field)
    if changed and not dry_run:
        instance.save(update_fields=changed)


def localized_updates(existing, names, with_aliases):
    if existing.source_managed and with_aliases:
        return {"name_en": names.get("name_en"), "name_fa": names.get("name_fa")}
    return {field: name for field, name in names.items() if getattr(existing, field) is None}


def region_identity(country, source_id, token, suffix, *, dry_run):
    query = Region.objects.all()
    if not dry_run:
        query = query.select_for_update(no_key=True)
    matches = list(query.filter(geonames_id=source_id))
    by_token = query.filter(country_id=country, geonames_admin1=token).first()
    if by_token:
        matches.append(by_token)
    if suffix:
        by_iso = query.filter(country_id=country, subdivision_suffix=suffix).first()
        if by_iso:
            matches.append(by_iso)
    if len({match.pk for match in matches}) > 1:
        raise ImportConflict("Conflicting region identifiers.")
    existing = matches[0] if matches else None
    if existing and (
        existing.country_id != country
        or existing.geonames_id not in (None, source_id)
        or (suffix and existing.subdivision_suffix not in (None, suffix))
    ):
        raise ImportConflict("Region identifiers require reconciliation.")
    return existing


def publish_regions(cursor, country, regions, with_aliases, *, dry_run):
    crosswalk = {pk: (suffix, token) for suffix, token, pk, _, _ in DEMO_CROSSWALK}
    cursor.execute("TRUNCATE pg_temp.geonames_region_map")
    for source_id, token, name in regions:
        suffix, expected_token = crosswalk.get(source_id, (None, token))
        if suffix and (country != "DE" or expected_token != token):
            raise ImportConflict("German demo region crosswalk failed source verification.")
        existing = region_identity(country, source_id, token, suffix, dry_run=dry_run)
        if (
            existing is None
            and Region.objects.filter(
                country_id=country, geonames_id__isnull=True, name__iexact=name
            ).exists()
        ):
            raise ImportConflict("An existing curated region requires an explicit mapping.")
        names = small_names(cursor, source_id, with_aliases)
        if existing:
            values = {
                "geonames_id": source_id,
                "geonames_admin1": token,
                **localized_updates(existing, names, with_aliases),
            }
            if suffix:
                values["subdivision_suffix"] = suffix
            if existing.source_managed:
                values["name"] = name
            update_fields(existing, values, dry_run=dry_run)
            region_id = existing.pk
        elif not dry_run:
            region_id = Region.objects.create(
                country_id=country,
                geonames_id=source_id,
                geonames_admin1=token,
                name=name,
                subdivision_suffix=suffix,
                source_managed=True,
                **names,
            ).pk
        else:
            # Dry runs use source IDs for new regions to predict the presence of a join.
            region_id = -source_id
        cursor.execute(
            "INSERT INTO pg_temp.geonames_region_map VALUES (%s, %s)", (token, region_id)
        )


def country_stats(cursor, code, number_regions):
    cursor.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE region.region_id IS NULL),
               count(*) FILTER (WHERE place.admin1 IS NOT NULL AND region.region_id IS NULL),
               count(place.name_en), count(place.name_fa)
        FROM pg_temp.geonames_places place
        LEFT JOIN pg_temp.geonames_region_map region ON place.admin1 = region.token
        WHERE place.country = %s
    """,
        (code,),
    )
    cities, regionless, unresolved_region, english, persian = cursor.fetchone()
    cursor.execute(
        """
        SELECT (SELECT count(*) FROM locations_city city
                WHERE (city.fallback_country_id = %s OR city.region_id = ANY(
                      ARRAY(SELECT id FROM locations_region WHERE country_id = %s)))
                  AND city.geonames_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM pg_temp.geonames_places place
                    WHERE place.source_id = city.geonames_id AND place.country = %s)),
               (SELECT count(*) FROM locations_region old
                WHERE old.country_id = %s AND old.geonames_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM pg_temp.geonames_region_map map
                    WHERE map.region_id = old.id))
    """,
        (code, code, code, code),
    )
    missing, missing_regions = cursor.fetchone()
    return {
        "cities": cities,
        "regions": number_regions,
        "regionless": regionless,
        "unresolved_region": unresolved_region,
        "english": english,
        "persian": persian,
        "missing_cities": missing,
        "missing_regions": missing_regions,
    }


@transaction.atomic
def publish_country(
    cursor, code, source, regions, declared_count, rejected_places, with_aliases, run, dry_run
):
    cursor.execute("SET LOCAL lock_timeout = '10s'")
    cursor.execute("SET LOCAL statement_timeout = '180s'")
    query = Country.objects.filter(pk=code)
    country = (query if dry_run else query.select_for_update(no_key=True)).first()
    if country and run and country.geonames_import_id == run.pk:
        return run.report.get("countries", {}).get(code, {})
    if country and country.geonames_import_id and run:
        prior = country.geonames_import
        if prior.snapshot_date > run.snapshot_date or (
            prior.snapshot_date == run.snapshot_date and prior.files != run.files
        ):
            raise ImportConflict("Snapshot predates or conflicts with the published snapshot.")
    name, source_id = source
    if (
        source_id is not None
        and Country.objects.filter(geonames_id=source_id).exclude(pk=code).exists()
    ):
        raise ImportConflict("GeoNames country identifier belongs to another country.")
    if country and country.geonames_id is not None and country.geonames_id != source_id:
        raise ImportConflict("Existing country identifier requires reconciliation.")
    names = small_names(cursor, source_id, with_aliases)
    if country is None and not dry_run:
        country = Country.objects.create(
            code=code, name=name, geonames_id=source_id, source_managed=True, **names
        )
    publish_regions(cursor, code, regions, with_aliases, dry_run=dry_run)
    demo_source_ids = list(DEMO_CITY_IDS)
    cursor.execute(CITY_CONFLICTS, (code, code, demo_source_ids, code, demo_source_ids))
    conflicts, examples = cursor.fetchone()
    if conflicts:
        raise ImportConflict(
            f"{conflicts} city identities require explicit reconciliation. Examples: {examples}."
        )
    stats = country_stats(cursor, code, len(regions))
    stats["unverified_regions"] = declared_count - len(regions)
    stats["rejected_places"] = rejected_places
    if stats["cities"] > 1_000_000:
        raise ImportConflict("Country exceeds the validated publication transaction budget.")
    stats["coverage"] = (
        Country.Coverage.LIMITED
        if not stats["cities"]
        or stats["unresolved_region"]
        or stats["missing_cities"]
        or stats["missing_regions"]
        or stats["unverified_regions"]
        or stats["rejected_places"]
        else Country.Coverage.IMPORTED
    )
    if not dry_run:
        cursor.execute(
            PUBLISH_CITIES, (code, with_aliases, with_aliases, with_aliases, with_aliases)
        )
        stats["rows_written"] = cursor.rowcount
        update_fields(
            country,
            {
                "geonames_id": source_id,
                "coverage": stats["coverage"],
                "geonames_import": run,
                **({"name": name} if country.source_managed else {}),
                **localized_updates(country, names, with_aliases),
            },
            dry_run=False,
        )
        # Persist the checkpoint in the same commit as its catalog changes.
        run.report["countries"][code] = stats
        run.save(update_fields=("report",))
    return stats


def import_snapshot(directory: Path, snapshot, files, *, dry_run):
    if not connection.get_autocommit():
        raise SourceError("The snapshot importer requires its own autocommit connection.")
    reasons = Counter()
    countries = parse_countries(
        source_rows(directory, "countryInfo.txt", files["countryInfo.txt"], 19), reasons
    )
    declared_regions = parse_regions(
        source_rows(directory, "admin1CodesASCII.txt", files["admin1CodesASCII.txt"], 4),
        countries,
        reasons,
    )
    fingerprint = hashlib.sha256(
        json.dumps([POLICY_VERSION, snapshot.isoformat(), files], sort_keys=True).encode()
    ).hexdigest()
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_ID,))
        if not cursor.fetchone()[0]:
            raise SourceError("Another GeoNames import is running.")
        try:
            cursor.execute(CREATE_STAGE)
            rejected_places = Counter()
            verified = stage_places(
                cursor,
                source_rows(directory, "allCountries.zip", files["allCountries.zip"], 19),
                countries,
                declared_regions,
                reasons,
                rejected_places,
            )
            if not reasons["candidate_cities"]:
                raise SourceError("No eligible populated places in the snapshot.")
            with_aliases = NAME_ARCHIVE in files
            if with_aliases:
                stage_aliases(
                    cursor,
                    source_rows(directory, NAME_ARCHIVE, files[NAME_ARCHIVE], 10),
                    snapshot,
                    reasons,
                )
            regions_by_country = {country: [] for country in countries}
            for source_id, (country, token, name) in declared_regions.items():
                if source_id in verified:
                    regions_by_country[country].append((source_id, token, name))
                else:
                    reasons["unverified_admin1"] += 1
            run = None
            if not dry_run:
                run, _ = GeoNamesImport.objects.get_or_create(
                    fingerprint=fingerprint, defaults={"snapshot_date": snapshot, "files": files}
                )
                run.status = "running"
                run.finished_at = None
                run.report.setdefault("countries", {})
                run.save(update_fields=("status", "finished_at", "report"))
            report = {
                "fingerprint": fingerprint,
                "snapshot": snapshot.isoformat(),
                "dry_run": dry_run,
                "source_counts": dict(reasons),
                "countries": {},
                "conflicts": {},
            }
            declared_counts = Counter(country for country, _, _ in declared_regions.values())
            for code, source in sorted(countries.items()):
                try:
                    report["countries"][code] = publish_country(
                        cursor,
                        code,
                        source,
                        regions_by_country[code],
                        declared_counts[code],
                        rejected_places[code],
                        with_aliases,
                        run,
                        dry_run,
                    )
                except ImportConflict as error:
                    report["conflicts"][code] = str(error)
            if run:
                run.report = report
                run.status = "partial" if report["conflicts"] else "completed"
                run.finished_at = timezone.now()
                run.save(update_fields=("report", "status", "finished_at"))
            return report
        finally:
            if connection.is_usable():
                cursor.execute(DROP_STAGE + "DROP TABLE IF EXISTS pg_temp.geonames_best_names")
                cursor.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
