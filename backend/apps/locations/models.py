from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

COUNTRY_CODE = r"\A[A-Z]{2}\Z"
SUBDIVISION_SUFFIX = r"\A[A-Z0-9]{1,3}\Z"
nonblank_name = RegexValidator(r"\S", "Enter a nonblank name.")


def validate_timezone(value):
    try:
        ZoneInfo(value)
    except ValueError, ZoneInfoNotFoundError:
        raise ValidationError("Enter an IANA timezone.", code="invalid_timezone") from None


class Country(models.Model):
    code = models.CharField(
        max_length=2, primary_key=True, validators=[RegexValidator(COUNTRY_CODE)]
    )
    name = models.CharField(max_length=150, validators=[nonblank_name])
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "countries"
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=COUNTRY_CODE), name="loc_country_code_ck"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=r"[^[:space:]]"), name="loc_country_name_ck"
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class Region(models.Model):
    country = models.ForeignKey(Country, on_delete=models.PROTECT, related_name="regions")
    subdivision_suffix = models.CharField(
        max_length=3, blank=True, null=True, validators=[RegexValidator(SUBDIVISION_SUFFIX)]
    )
    name = models.CharField(max_length=150, validators=[nonblank_name])
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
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


class City(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    region = models.ForeignKey(Region, on_delete=models.PROTECT, related_name="cities")
    name = models.CharField(max_length=150, validators=[nonblank_name])
    timezone = models.CharField(
        max_length=64, blank=True, null=True, validators=[validate_timezone]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "cities"
        constraints = [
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
        ]

    @property
    def is_available(self):
        return self.is_active and self.region.is_active and self.region.country.is_active

    def __str__(self):
        return self.name


class UserLocationPreference(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.CASCADE
    )
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name="user_preferences")
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_available(self):
        return self.city.is_available
