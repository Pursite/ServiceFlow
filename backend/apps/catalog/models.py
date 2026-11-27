from unicodedata import category

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

SLUG_PATTERN = r"\A[a-z0-9]+(?:-[a-z0-9]+)*\Z"
NONBLANK_PATTERN = r"[^[:space:]]"
TEMPLATE_NAME_CONSTRAINT = "catalog_servicetemplate_name_ci_uniq"

validate_catalog_slug = RegexValidator(
    SLUG_PATTERN,
    "Use lowercase ASCII letters and digits separated by single hyphens.",
)


def validate_catalog_name(value):
    if not value.strip():
        raise ValidationError("Enter a nonblank name.", code="blank_name")
    if any(category(character) in {"Cc", "Zl", "Zp"} for character in value):
        raise ValidationError(
            "Enter a single-line name without control characters.", code="invalid_name"
        )


def validate_catalog_description(value):
    if any(category(character) == "Cc" and character not in "\r\n" for character in value):
        raise ValidationError(
            "Enter a description without control characters other than line breaks.",
            code="invalid_description",
        )


class CatalogEntry(models.Model):
    slug = models.SlugField(
        max_length=80,
        db_index=False,
        db_collation="C",
        validators=[validate_catalog_slug],
    )
    name = models.CharField(max_length=120, validators=[validate_catalog_name])
    name_fa = models.CharField(
        max_length=120, blank=True, default="", validators=[validate_catalog_name]
    )
    description = models.CharField(
        max_length=1000, blank=True, default="", validators=[validate_catalog_description]
    )
    description_fa = models.CharField(
        max_length=1000, blank=True, default="", validators=[validate_catalog_description]
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ("sort_order", Lower("name"), "slug")
        constraints = [
            models.UniqueConstraint(fields=["slug"], name="%(app_label)s_%(class)s_slug_uniq"),
            models.CheckConstraint(
                condition=Q(slug__regex=SLUG_PATTERN), name="%(app_label)s_%(class)s_slug_ck"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NONBLANK_PATTERN),
                name="%(app_label)s_%(class)s_name_ck",
            ),
            models.CheckConstraint(
                condition=Q(name_fa="") | Q(name_fa__regex=NONBLANK_PATTERN),
                name="%(app_label)s_%(class)s_name_fa_ck",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.slug})"


class Profession(CatalogEntry):
    """A platform-wide occupation or professional specialization."""


class BusinessCategory(CatalogEntry):
    """A platform-wide business classification with advisory profession links."""

    professions = models.ManyToManyField(
        Profession,
        related_name="business_categories",
        blank=True,
        help_text="Professions suggested when a business selects this category.",
    )

    class Meta(CatalogEntry.Meta):
        verbose_name_plural = "business categories"


class ServiceTemplate(CatalogEntry):
    """A global service suggestion with advisory classifications and duration."""

    suggested_duration_minutes = models.IntegerField(
        null=True, blank=True, default=None, validators=[MinValueValidator(1)]
    )
    business_categories = models.ManyToManyField(
        BusinessCategory, related_name="service_templates", blank=True
    )
    professions = models.ManyToManyField(Profession, related_name="service_templates", blank=True)

    class Meta(CatalogEntry.Meta):
        constraints = [
            *CatalogEntry.Meta.constraints,
            models.UniqueConstraint(Lower("name"), name=TEMPLATE_NAME_CONSTRAINT),
            models.CheckConstraint(
                condition=Q(suggested_duration_minutes__isnull=True)
                | Q(suggested_duration_minutes__gt=0),
                name="catalog_servicetemplate_duration_ck",
            ),
        ]
