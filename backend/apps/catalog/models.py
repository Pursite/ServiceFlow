from unicodedata import category
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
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


MEDICAL_CATEGORY = "medical-dental"


class MedicalDiscipline(models.TextChoices):
    MEDICAL = "MEDICAL", "Medical"
    DENTAL = "DENTAL", "Dental"
    ALLIED = "ALLIED", "Allied health"


class Profession(CatalogEntry):
    """A platform-wide occupation or professional specialization."""

    medical_discipline = models.CharField(
        max_length=7, choices=MedicalDiscipline, null=True, blank=True
    )

    class Meta(CatalogEntry.Meta):
        constraints = [
            *CatalogEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(medical_discipline__isnull=True)
                | Q(medical_discipline__in=MedicalDiscipline.values),
                name="catalog_profession_medical_discipline_ck",
            ),
        ]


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

    is_medical_appointment = models.BooleanField(default=False)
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


class ServiceKind(models.TextChoices):
    TEMPLATE = "TEMPLATE", "Template"
    CUSTOM = "CUSTOM", "Custom"


MAX_PRICE_TOMANS = 999_999_999
MAX_DURATION_MINUTES = 720
MAX_BUFFER_MINUTES = 180


class Service(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, db_index=False)
    template = models.ForeignKey(ServiceTemplate, on_delete=models.PROTECT, null=True, blank=True)
    kind = models.CharField(max_length=8, choices=ServiceKind)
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
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "template"], name="service_template_once"),
            models.UniqueConstraint(
                fields=["id", "tenant", "kind"], name="service_tenant_kind_key"
            ),
            models.CheckConstraint(
                condition=Q(kind=ServiceKind.TEMPLATE, template__isnull=False)
                | Q(kind=ServiceKind.CUSTOM, template__isnull=True),
                name="service_kind_template_ck",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NONBLANK_PATTERN)
                & (Q(name_fa="") | Q(name_fa__regex=NONBLANK_PATTERN)),
                name="service_names_ck",
            ),
        ]

    def __str__(self):
        return self.name


class StaffService(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, db_index=False)
    staff_profile = models.ForeignKey(
        "tenants.StaffProfile", on_delete=models.PROTECT, db_index=False, related_name="offerings"
    )
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="offerings")
    definition_kind = models.CharField(max_length=8, choices=ServiceKind, editable=False)
    price_tomans = models.PositiveBigIntegerField(validators=[MaxValueValidator(MAX_PRICE_TOMANS)])
    duration_minutes = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_DURATION_MINUTES)]
    )
    buffer_before_minutes = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(MAX_BUFFER_MINUTES)]
    )
    buffer_after_minutes = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(MAX_BUFFER_MINUTES)]
    )
    is_active = models.BooleanField(default=False)
    name_override = models.CharField(
        max_length=120, null=True, blank=True, default=None, validators=[validate_catalog_name]
    )
    name_fa_override = models.CharField(
        max_length=120, null=True, blank=True, default=None, validators=[validate_catalog_name]
    )
    description_override = models.CharField(
        max_length=1000,
        null=True,
        blank=True,
        default=None,
        validators=[validate_catalog_description],
    )
    description_fa_override = models.CharField(
        max_length=1000,
        null=True,
        blank=True,
        default=None,
        validators=[validate_catalog_description],
    )
    revision = models.PositiveBigIntegerField(default=1, validators=[MinValueValidator(1)])
    creation_key = models.UUIDField(editable=False)
    creation_fingerprint = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["tenant", "id"], name="offering_tenant_list_idx"),
            models.Index(fields=["staff_profile", "id"], name="offering_staff_list_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["id", "tenant", "staff_profile", "service"],
                name="offering_booking_scope_uq",
            ),
            models.UniqueConstraint(
                fields=["staff_profile", "service"], name="offering_staff_service_once"
            ),
            models.UniqueConstraint(
                fields=["staff_profile", "creation_key"], name="offering_creation_once"
            ),
            models.UniqueConstraint(
                fields=["service"],
                condition=Q(definition_kind=ServiceKind.CUSTOM),
                name="offering_custom_once",
            ),
            models.CheckConstraint(
                condition=Q(definition_kind=ServiceKind.TEMPLATE)
                | Q(
                    definition_kind=ServiceKind.CUSTOM,
                    name_override__isnull=True,
                    name_fa_override__isnull=True,
                    description_override__isnull=True,
                    description_fa_override__isnull=True,
                ),
                name="offering_text_kind_ck",
            ),
            models.CheckConstraint(
                condition=(Q(name_override__isnull=True) | Q(name_override__regex=NONBLANK_PATTERN))
                & (
                    Q(name_fa_override__isnull=True)
                    | Q(name_fa_override="")
                    | Q(name_fa_override__regex=NONBLANK_PATTERN)
                ),
                name="offering_names_ck",
            ),
            models.CheckConstraint(
                condition=Q(
                    price_tomans__range=(0, MAX_PRICE_TOMANS),
                    duration_minutes__range=(1, MAX_DURATION_MINUTES),
                    buffer_before_minutes__range=(0, MAX_BUFFER_MINUTES),
                    buffer_after_minutes__range=(0, MAX_BUFFER_MINUTES),
                    revision__gte=1,
                ),
                name="offering_commercial_bounds_ck",
            ),
        ]
