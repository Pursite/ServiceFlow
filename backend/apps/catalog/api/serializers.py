from unicodedata import category

from rest_framework import serializers

from apps.accounts.api.serializers import StrictInput, Text

from ..models import SLUG_PATTERN, MedicalDiscipline
from ..text import localized_name, normalized_text


class CatalogSearch(Text):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if any(category(character) == "Cc" for character in value):
            self.fail("invalid")
        return normalized_text(value)


class SlugQuery(serializers.RegexField):
    def __init__(self):
        super().__init__(SLUG_PATTERN, required=False, trim_whitespace=False, max_length=80)

    def run_validation(self, data=serializers.empty):
        if data == "":
            self.fail("invalid")
        return super().run_validation(data)


class CategoryQuery(StrictInput):
    lang = serializers.ChoiceField(choices=("en", "fa"), required=False)
    search = CatalogSearch(required=False, allow_blank=True, trim_whitespace=False, max_length=100)


class ProfessionQuery(CategoryQuery):
    business_category = SlugQuery()
    medical_discipline = serializers.ChoiceField(choices=MedicalDiscipline.values, required=False)


class TemplateQuery(CategoryQuery):
    business_category = SlugQuery()
    profession = SlugQuery()


class CatalogEntryResponse(serializers.Serializer):
    slug = serializers.CharField(max_length=80)
    name = serializers.CharField(max_length=120)
    display_name = serializers.SerializerMethodField()
    display_description = serializers.SerializerMethodField()

    def get_display_name(self, entry) -> str:
        return localized_name(entry, self.context.get("lang"))

    def get_display_description(self, entry) -> str:
        if self.context.get("lang") == "fa":
            return entry.description_fa or entry.description
        return entry.description


class ProfessionResponse(CatalogEntryResponse):
    medical_discipline = serializers.ChoiceField(choices=MedicalDiscipline.values, allow_null=True)


class ServiceTemplateResponse(CatalogEntryResponse):
    suggested_duration_minutes = serializers.IntegerField(allow_null=True, min_value=1)
