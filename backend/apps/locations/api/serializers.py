import re
from unicodedata import category

from rest_framework import serializers

from apps.accounts.api.serializers import StrictInput, Text

UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class CountryCode(Text):
    def __init__(self, **kwargs):
        super().__init__(min_length=2, max_length=2, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not re.fullmatch(r"[A-Za-z]{2}", value):
            self.fail("invalid")
        return value.upper()


class CityID(serializers.UUIDField):
    def to_internal_value(self, data):
        if not isinstance(data, str) or not UUID_PATTERN.fullmatch(data):
            self.fail("invalid")
        return super().to_internal_value(data)


class RegionQuery(StrictInput):
    country = CountryCode()


class CityFilters(StrictInput):
    country = CountryCode(required=False)
    search = Text(required=False, allow_blank=True, max_length=100)

    def validate_search(self, value):
        if any(category(character) == "Cc" for character in value):
            raise serializers.ValidationError("Enter a city name.", code="invalid")
        return value


class CityQuery(CityFilters):
    page = serializers.RegexField(r"\A[1-9][0-9]{0,9}\Z", required=False, trim_whitespace=False)


class CityDetailInput(StrictInput):
    city_id = CityID()


class PreferenceInput(CityDetailInput):
    country = CountryCode(required=False)


class CountryResponse(serializers.Serializer):
    code = serializers.CharField(min_length=2, max_length=2)
    name = serializers.CharField()


class RegionMetadata(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField(allow_null=True)
    name = serializers.CharField()


class RegionResponse(RegionMetadata):
    country = CountryResponse()


class CityResponse(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    timezone = serializers.CharField(allow_null=True)
    region = RegionMetadata()
    country = CountryResponse(source="region.country")


class PreferenceResponse(serializers.Serializer):
    city = CityResponse(allow_null=True)
    updated_at = serializers.DateTimeField(allow_null=True)
    is_available = serializers.BooleanField()
