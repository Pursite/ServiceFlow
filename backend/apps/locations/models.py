from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower, Upper

COUNTRY_CODE = r"\A[A-Z]{2}\Z"
SUBDIVISION_SUFFIX = r"\A[A-Z0-9]{1,3}\Z"
nonblank_name = RegexValidator(r"\S", "Enter a nonblank name.")


def validate_timezone(value):
    try:
        ZoneInfo(value)
    except ValueError, ZoneInfoNotFoundError:
        raise ValidationError("Enter an IANA timezone.", code="invalid_timezone") from None


class GeoNamesImport(models.Model):
    fingerprint = models.CharField(max_length=64, primary_key=True)
    snapshot_date = models.DateField()
    files = models.JSONField()
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)
    status = models.CharField(max_length=12, default="running")
    report = models.JSONField(default=dict)


class CatalogEntry(models.Model):
    geonames_id = models.PositiveBigIntegerField(null=True, blank=True, unique=True, editable=False)
    source_managed = models.BooleanField(default=False, db_default=False)
    name_en = models.CharField(max_length=400, null=True, blank=True)
    name_fa = models.CharField(max_length=400, null=True, blank=True)

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=Q(geonames_id__isnull=True) | Q(geonames_id__gt=0),
                name="%(app_label)s_%(class)s_source_id_ck",
            )
        ]


class Country(CatalogEntry):
    class Coverage(models.TextChoices):
        NOT_IMPORTED = "not_imported", "Not imported"
        IMPORTED = "imported", "Imported"
        LIMITED = "limited", "Limited"

    coverage = models.CharField(
        max_length=12,
        choices=Coverage,
        default=Coverage.NOT_IMPORTED,
        db_default=Coverage.NOT_IMPORTED,
    )
    geonames_import = models.ForeignKey(
        GeoNamesImport, null=True, on_delete=models.PROTECT, editable=False
    )

    code = models.CharField(
        max_length=2, primary_key=True, validators=[RegexValidator(COUNTRY_CODE)]
    )
    name = models.CharField(max_length=150, validators=[nonblank_name])
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "countries"
        constraints = [
            *CatalogEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(code__regex=COUNTRY_CODE), name="loc_country_code_ck"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=r"[^[:space:]]"), name="loc_country_name_ck"
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class Region(CatalogEntry):
    iran_source_id = models.PositiveBigIntegerField(null=True, unique=True, editable=False)
    geonames_admin1 = models.CharField(max_length=20, null=True, blank=True, editable=False)
    country = models.ForeignKey(Country, on_delete=models.PROTECT, related_name="regions")
    subdivision_suffix = models.CharField(
        max_length=3, blank=True, null=True, validators=[RegexValidator(SUBDIVISION_SUFFIX)]
    )
    name = models.CharField(max_length=200, validators=[nonblank_name])
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            *CatalogEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(iran_source_id__isnull=True) | Q(iran_source_id__gt=0, country_id="IR"),
                name="loc_region_iran_source_ck",
            ),
            models.UniqueConstraint(
                fields=["country", "geonames_admin1"], name="loc_region_admin1_uniq"
            ),
            models.CheckConstraint(
                condition=Q(geonames_id__isnull=True, geonames_admin1__isnull=True)
                | Q(
                    geonames_id__isnull=False,
                    geonames_admin1__regex=r"\A[A-Za-z0-9_-]{1,20}\Z",
                    geonames_admin1__isnull=False,
                ),
                name="loc_region_admin1_pair_ck",
            ),
            models.UniqueConstraint(
                fields=["country", "subdivision_suffix"],
                condition=Q(subdivision_suffix__isnull=False),
                name="loc_region_subdivision_uniq",
            ),
            models.CheckConstraint(
                condition=Q(subdivision_suffix__isnull=True)
                | Q(subdivision_suffix__regex=SUBDIVISION_SUFFIX),
                name="loc_region_subdivision_ck",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=r"[^[:space:]]"), name="loc_region_name_ck"
            ),
        ]

    @property
    def code(self):
        return f"{self.country_id}-{self.subdivision_suffix}" if self.subdivision_suffix else None

    def __str__(self):
        return f"{self.name} ({self.code or self.country_id})"


class City(CatalogEntry):
    iran_source_id = models.PositiveBigIntegerField(null=True, editable=False)
    iran_county_id = models.PositiveBigIntegerField(null=True, editable=False)
    iran_district_id = models.PositiveBigIntegerField(null=True, editable=False)
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    region = models.ForeignKey(
        Region, on_delete=models.PROTECT, related_name="cities", null=True, blank=True
    )
    fallback_country = models.ForeignKey(
        Country, on_delete=models.PROTECT, related_name="regionless_cities", null=True, blank=True
    )
    name = models.CharField(max_length=200, validators=[nonblank_name])
    timezone = models.CharField(
        max_length=64, blank=True, null=True, validators=[validate_timezone]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "cities"
        constraints = [
            *CatalogEntry.Meta.constraints,
            models.UniqueConstraint(
                fields=("iran_source_id",),
                condition=Q(iran_source_id__isnull=False),
                name="loc_city_iran_source_uniq",
            ),
            models.CheckConstraint(
                condition=Q(
                    iran_source_id__isnull=True,
                    iran_county_id__isnull=True,
                    iran_district_id__isnull=True,
                )
                | Q(
                    iran_source_id__isnull=False,
                    iran_source_id__gt=0,
                    iran_county_id__isnull=False,
                    iran_county_id__gt=0,
                    iran_district_id__isnull=False,
                    iran_district_id__gt=0,
                    region__isnull=False,
                    fallback_country__isnull=True,
                ),
                name="loc_city_iran_source_ck",
            ),
            models.CheckConstraint(
                condition=Q(region__isnull=False, fallback_country__isnull=True)
                | Q(region__isnull=True, fallback_country__isnull=False),
                name="loc_city_parent_ck",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=r"[^[:space:]]"), name="loc_city_name_ck"
            ),
            models.CheckConstraint(
                condition=Q(timezone__isnull=True) | ~Q(timezone=""), name="loc_city_timezone_ck"
            ),
        ]
        indexes = [
            models.Index(
                "region",
                Lower("name"),
                "id",
                condition=Q(is_active=True),
                name="loc_city_active_idx",
            ),
            models.Index(
                "fallback_country",
                Lower("name"),
                "id",
                condition=Q(is_active=True),
                name="loc_city_fallback_idx",
            ),
            *[
                GinIndex(
                    OpClass(Upper(field), name="gin_trgm_ops"),
                    condition=Q(is_active=True),
                    name=f"loc_city_{field}_trgm",
                )
                for field in ("name", "name_en", "name_fa")
            ],
        ]

    @property
    def country(self):
        return self.region.country if self.region_id is not None else self.fallback_country

    @property
    def is_available(self):
        return (
            self.is_active
            and self.iran_source_id is not None
            and self.region_id is not None
            and self.region.is_active
            and self.region.iran_source_id is not None
            and self.region.country_id == "IR"
            and self.region.country.is_active
        )

    def __str__(self):
        return self.name


class IranCatalogRelease(models.Model):
    fingerprint = models.CharField(max_length=64, primary_key=True)
    version = models.CharField(max_length=32)
    source_year = models.PositiveSmallIntegerField()
    files = models.JSONField()
    published_at = models.DateTimeField(auto_now_add=True)
    is_current = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("is_current",),
                condition=Q(is_current=True),
                name="loc_one_current_iran_release",
            ),
        ]


class UserLocationPreference(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.CASCADE
    )
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name="user_preferences")
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_available(self):
        return self.city.is_available


class IranCleanupRun(models.Model):
    fingerprint = models.CharField(max_length=64, primary_key=True)
    plan = models.JSONField()
    backup_reference = models.CharField(max_length=512)
    epoch = models.PositiveBigIntegerField()
    phase = models.PositiveSmallIntegerField(default=0)
    checkpoint = models.CharField(max_length=36, blank=True, default="")
    deleted = models.JSONField(default=dict)


class IranGeographyEpoch(models.Model):
    """A transactional change counter for the three geographic tables."""

    id = models.PositiveSmallIntegerField(primary_key=True)
    revision = models.PositiveBigIntegerField(default=0)
