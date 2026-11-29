import re
from unicodedata import category

from rest_framework import serializers

from apps.accounts.api.serializers import StrictInput, Text

from ..selectors import IRAN

UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class CountryCode(Text):
    default_error_messages = {"invalid_choice": "Select Iran."}

    def __init__(self, **kwargs):
        super().__init__(min_length=2, max_length=2, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not re.fullmatch(r"[A-Za-z]{2}", value):
            self.fail("invalid")
        if value.upper() != IRAN:
            self.fail("invalid_choice", input=value)
        return IRAN


class CityID(serializers.UUIDField):
    def to_internal_value(self, data):
        if not isinstance(data, str) or not UUID_PATTERN.fullmatch(data):
            self.fail("invalid")
        return super().to_internal_value(data)


class LanguageQuery(StrictInput):
    lang = serializers.ChoiceField(choices=("en", "fa"), required=False)


class CountryQuery(LanguageQuery):
    search = Text(required=False, allow_blank=True, max_length=100)

    def validate_search(self, value):
        if any(category(character) == "Cc" for character in value):
            raise serializers.ValidationError("Enter a location name.", code="invalid")
        return value


class RegionQuery(CountryQuery):
    country = CountryCode(default=IRAN)


class RegionID(serializers.IntegerField):
    def to_internal_value(self, data):
        if not isinstance(data, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", data):
            self.fail("invalid")
        return super().to_internal_value(data)


class CityFilters(CountryQuery):
    country = CountryCode(default=IRAN)
    region_id = RegionID(required=False, min_value=1, max_value=2**63 - 1)


class CityQuery(CityFilters):
    page = serializers.RegexField(r"\A[1-9][0-9]{0,9}\Z", required=False, trim_whitespace=False)


class CityDetailInput(StrictInput):
    city_id = CityID()


class PreferenceInput(CityDetailInput):
    country = CountryCode(default=IRAN)
    region_id = serializers.IntegerField(required=False, min_value=1, max_value=2**63 - 1)


class NamedResponse(serializers.Serializer):
    display_name = serializers.SerializerMethodField()

    def get_display_name(self, obj) -> str:
        localized = {"en": obj.name_en, "fa": obj.name_fa}
        return localized.get(self.context.get("lang")) or obj.name


class CountryResponse(NamedResponse):
    code = serializers.CharField(min_length=2, max_length=2)
    name = serializers.CharField()
    coverage = serializers.ChoiceField(choices=("not_imported", "imported", "limited"))


class RegionMetadata(NamedResponse):
    id = serializers.IntegerField()
    code = serializers.CharField(allow_null=True)
    name = serializers.CharField()


class RegionResponse(RegionMetadata):
    country = CountryResponse()


class CityResponse(NamedResponse):
    id = serializers.UUIDField()
    name = serializers.CharField()
    timezone = serializers.CharField(allow_null=True)
    region = RegionMetadata(allow_null=True)
    country = CountryResponse()


class PreferenceResponse(serializers.Serializer):
    city = CityResponse(allow_null=True)
    updated_at = serializers.DateTimeField(allow_null=True)
    is_available = serializers.BooleanField()
