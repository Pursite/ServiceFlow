"""A repeatable-read cleanup plan and transactional keyset checkpoints."""

from django.db import connection, transaction

from apps.tenants.models import BusinessLocation

from .iran_import import ADVISORY_LOCK, database_identity, fingerprint
from .models import (
    City,
    Country,
    IranCatalogRelease,
    IranCleanupRun,
    IranGeographyEpoch,
    Region,
    UserLocationPreference,
)
from .selectors import IRAN, active_cities, active_regions

MODELS = (City, Region, Country)
FK_SHAPES = {
    ("locations_city", "locations_country", "fallback_country_id", "code"),
    ("locations_city", "locations_region", "region_id", "id"),
    ("locations_region", "locations_country", "country_id", "code"),
    ("locations_userlocationpreference", "locations_city", "city_id", "id"),
    ("tenants_businesslocation", "locations_city", "city_id", "id"),
    ("tenants_businesslocation", "locations_region", "region_id", "id"),
    ("tenants_businesslocation", "locations_country", "fallback_country_id", "code"),
}


def context(cursor):
    target = database_identity(cursor)
    cursor.execute("SELECT oid FROM pg_database WHERE datname = current_database()")
    target["database_oid"] = cursor.fetchone()[0]
    cursor.execute("""
        SELECT conrelid::regclass::text, confrelid::regclass::text, a.attname, b.attname,
               confdeltype, convalidated
        FROM pg_constraint
        LEFT JOIN pg_attribute a ON a.attrelid = conrelid AND a.attnum = conkey[1]
            AND cardinality(conkey) = 1
        LEFT JOIN pg_attribute b ON b.attrelid = confrelid AND b.attnum = confkey[1]
            AND cardinality(confkey) = 1
        WHERE contype = 'f' AND confrelid IN (
            'locations_country'::regclass, 'locations_region'::regclass, 'locations_city'::regclass
        )
        ORDER BY 1, 2, 3
    """)
    actual = cursor.fetchall()
    if len(actual) != len(FK_SHAPES) or set(actual) != {(*shape, "a", True) for shape in FK_SHAPES}:
        raise ValueError("Unexpected geographic foreign key inventory.")
    cursor.execute("""
        SELECT tgrelid::regclass::text FROM pg_trigger
        WHERE tgname = 'locations_geography_changed'
        AND tgfoid = 'locations_record_geography_change()'::regprocedure
        AND tgenabled IN ('O', 'A')
    """)
    if {row[0] for row in cursor.fetchall()} != {model._meta.db_table for model in MODELS}:
        raise ValueError("Geographic change tracking is unavailable.")
    release = IranCatalogRelease.objects.get(is_current=True)
    if fingerprint(release.files) != release.pk:
        raise ValueError("Current catalog release metadata changed.")
    return {
        "target": target,
        "release": release.pk,
        "dependencies": [list(row) for row in actual],
        "epoch": IranGeographyEpoch.objects.get(pk=1).revision,
    }


def retired(model):
    if model is City:
        return City.objects.exclude(pk__in=active_cities().values("pk"))
    if model is Region:
        return Region.objects.exclude(country_id=IRAN, iran_source_id__isnull=False, is_active=True)
    return Country.objects.exclude(pk=IRAN)


def unreferenced(rows, model):
    if model is City:
        return rows.filter(user_preferences__isnull=True, businesslocation__isnull=True)
    if model is Region:
        return rows.filter(cities__isnull=True, businesslocation__isnull=True)
    return rows.filter(
        regions__isnull=True, regionless_cities__isnull=True, businesslocation__isnull=True
    )


def lock_geography(cursor):
    cursor.execute("SET LOCAL lock_timeout = '10s'")
    cursor.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK,))
    cursor.execute("""
        LOCK TABLE locations_country, locations_region, locations_city,
                   locations_irancatalogrelease IN SHARE ROW EXCLUSIVE MODE
    """)


def review(cursor, batch_size, *, expected=None):
    report = context(cursor)
    report["batch_size"] = batch_size
    report["selectable"] = {"cities": active_cities().count(), "provinces": len(active_regions())}
    if (
        expected is not None
        and (report["selectable"]["provinces"], report["selectable"]["cities"]) != expected
    ):
        raise ValueError("Selectable catalog counts differ from the approved release.")
    report["retired"] = {model._meta.model_name: retired(model).count() for model in MODELS}
    report["protected"] = {
        "city": report["retired"]["city"] - unreferenced(retired(City), City).count(),
        "business_locations": BusinessLocation.objects.count(),
    }
    report["reference_fingerprint"] = fingerprint(
        {
            "business_locations": list(
                BusinessLocation.objects.order_by("pk").values_list(
                    "pk", "region_id", "city_id", "fallback_country_id"
                )
            ),
            "preferences": list(
                UserLocationPreference.objects.order_by("pk").values_list("pk", "city_id")
            ),
        }
    )
    report["approval_fingerprint"] = fingerprint(report)
    return report


@transaction.atomic
def start(fingerprint_value, backup, batch_size, *, expected=None):
    with connection.cursor() as cursor:
        lock_geography(cursor)
        existing = IranCleanupRun.objects.filter(pk=fingerprint_value).first()
        if existing:
            if existing.backup_reference != backup or existing.plan["batch_size"] != batch_size:
                raise ValueError("Backup reference or batch size differs from the approved plan.")
            check_run(cursor, existing)
            return existing
        plan = review(cursor, batch_size, expected=expected)
        if plan["approval_fingerprint"] != fingerprint_value:
            raise ValueError("Cleanup preflight changed. Review a fresh plan.")
        return IranCleanupRun.objects.create(
            pk=fingerprint_value, plan=plan, backup_reference=backup, epoch=plan["epoch"]
        )


def check_run(cursor, run):
    live = context(cursor)
    if live["epoch"] != run.epoch or any(
        live[key] != run.plan[key] for key in ("target", "release", "dependencies")
    ):
        raise ValueError("Geography, release, database identity, or foreign keys changed.")


@transaction.atomic
def advance(run_id):
    with connection.cursor() as cursor:
        lock_geography(cursor)
        run = IranCleanupRun.objects.select_for_update().get(pk=run_id)
        check_run(cursor, run)
        if run.phase == len(MODELS):
            return run
        model = MODELS[run.phase]
        rows = retired(model)
        if run.checkpoint:
            rows = rows.filter(pk__gt=run.checkpoint)
        ids = list(rows.order_by("pk").values_list("pk", flat=True)[: run.plan["batch_size"]])
        if not ids:
            run.phase += 1
            run.checkpoint = ""
        else:
            candidates = list(
                unreferenced(model.objects.filter(pk__in=ids), model).values_list("pk", flat=True)
            )
            deleted = 0
            if candidates:
                # Let PostgreSQL enforce every reference. Never invoke ORM cascades.
                cursor.execute(
                    f"DELETE FROM {connection.ops.quote_name(model._meta.db_table)} "
                    f"WHERE {connection.ops.quote_name(model._meta.pk.column)} = ANY(%s)",
                    (candidates,),
                )
                deleted = cursor.rowcount
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            key = model._meta.model_name
            run.deleted[key] = run.deleted.get(key, 0) + deleted
            if run.deleted[key] > run.plan["retired"][key]:
                raise ValueError("Deletion exceeded the approved scope.")
            run.checkpoint = str(ids[-1])
        run.epoch = IranGeographyEpoch.objects.get(pk=1).revision
        run.save(update_fields=("phase", "checkpoint", "deleted", "epoch"))
        return run
