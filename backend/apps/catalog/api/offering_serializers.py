from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.accounts.api.serializers import StrictInput, Text

from ..models import (
    MAX_BUFFER_MINUTES,
    MAX_DURATION_MINUTES,
    SLUG_PATTERN,
    ServiceKind,
    validate_catalog_description,
    validate_catalog_name,
)
from ..money import PRICE_UNIT, parse_price
from ..text import normalized_text
from .serializers import CategoryQuery, ServiceTemplateResponse


class TomanPrice(Text):
    def __init__(self, **kwargs):
        super().__init__(max_length=9, trim_whitespace=False, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            return str(parse_price(value))
        except ValueError:
            self.fail("invalid")


class PriceUnit(serializers.ChoiceField):
    def __init__(self, **kwargs):
        super().__init__(choices=(PRICE_UNIT,), **kwargs)


class WholeMinutes(serializers.IntegerField):
    def to_internal_value(self, data):
        if type(data) is not int:
            self.fail("invalid")
        return super().to_internal_value(data)


class StrictBoolean(serializers.BooleanField):
    def to_internal_value(self, data):
        if type(data) is not bool:
            self.fail("invalid")
        return data


class DisplayText(Text):
    def __init__(self, *, multiline=False, **kwargs):
        self.multiline = multiline
        super().__init__(max_length=1000 if multiline else 120, trim_whitespace=False, **kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        value = normalized_text(data, multiline=self.multiline)
        if not value and not self.allow_blank:
            self.fail("blank")
        return super().to_internal_value(value)

    def run_validators(self, value):
        super().run_validators(value)
        if value:
            try:
                if self.multiline:
                    validate_catalog_description(value)
                else:
                    validate_catalog_name(value)
            except DjangoValidationError as error:
                raise serializers.ValidationError(error.message, code=error.code) from None


class OfferingTerms(StrictInput):
    price_tomans = TomanPrice()
    price_unit = PriceUnit()
    duration_minutes = WholeMinutes(min_value=1, max_value=MAX_DURATION_MINUTES)
    buffer_before_minutes = WholeMinutes(min_value=0, max_value=MAX_BUFFER_MINUTES, default=0)
    buffer_after_minutes = WholeMinutes(min_value=0, max_value=MAX_BUFFER_MINUTES, default=0)
    is_active = StrictBoolean(default=False)


class CreateTemplate(OfferingTerms):
    template_slug = serializers.RegexField(SLUG_PATTERN, trim_whitespace=False, max_length=80)
    name_override = DisplayText(allow_null=True, default=None)
    name_fa_override = DisplayText(allow_blank=True, allow_null=True, default=None)
    description_override = DisplayText(
        multiline=True, allow_blank=True, allow_null=True, default=None
    )
    description_fa_override = DisplayText(
        multiline=True, allow_blank=True, allow_null=True, default=None
    )


class CreateCustom(OfferingTerms):
    name = DisplayText()
    name_fa = DisplayText(allow_blank=True, default="")
    description = DisplayText(multiline=True, allow_blank=True, default="")
    description_fa = DisplayText(multiline=True, allow_blank=True, default="")


class LegacyCreationReplay:
    """Use the original fingerprint fields for already completed legacy requests."""

    def get_fields(self):
        fields = super().get_fields()
        del fields["price_tomans"], fields["price_unit"]
        fields["price_amount"] = serializers.RegexField(
            r"\A(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,3})?\Z",
            trim_whitespace=False,
            max_length=16,
        )
        fields["currency"] = serializers.ChoiceField(choices=("IRR",))
        return fields


class LegacyTemplateReplay(LegacyCreationReplay, CreateTemplate):
    pass


class LegacyCustomReplay(LegacyCreationReplay, CreateCustom):
    pass


class OverrideTerms(StrictInput):
    price_tomans = TomanPrice(required=False)
    price_unit = PriceUnit(required=False)
    duration_minutes = WholeMinutes(min_value=1, max_value=MAX_DURATION_MINUTES, required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Supply at least one field.", code="empty_patch")
        if ("price_tomans" in attrs) != ("price_unit" in attrs):
            raise serializers.ValidationError(
                "Supply the price and its unit together.", code="invalid_price_unit"
            )
        return attrs


class UpdateOffering(OverrideTerms):
    buffer_before_minutes = WholeMinutes(min_value=0, max_value=MAX_BUFFER_MINUTES, required=False)
    buffer_after_minutes = WholeMinutes(min_value=0, max_value=MAX_BUFFER_MINUTES, required=False)
    name = DisplayText(allow_null=True, required=False)
    name_fa = DisplayText(allow_blank=True, allow_null=True, required=False)
    description = DisplayText(multiline=True, allow_blank=True, allow_null=True, required=False)
    description_fa = DisplayText(multiline=True, allow_blank=True, allow_null=True, required=False)


class Activation(StrictInput):
    is_active = StrictBoolean()


class TemplateBrowseQuery(CategoryQuery):
    scope = serializers.ChoiceField(choices=("recommended", "all"), default="recommended")
    page = serializers.RegexField(r"\A[1-9][0-9]{0,7}\Z", required=False, trim_whitespace=False)


class OfferingQuery(StrictInput):
    is_active = serializers.ChoiceField(choices=("true", "false"), required=False)
    cursor = Text(required=False, max_length=256, trim_whitespace=False)


class ProviderOfferingQuery(OfferingQuery):
    provider_id = serializers.UUIDField(required=False)


class PublicQuery(StrictInput):
    lang = serializers.ChoiceField(choices=("en", "fa"), required=False)
    cursor = Text(required=False, max_length=256, trim_whitespace=False)


class RecommendedTemplate(ServiceTemplateResponse):
    category_match = serializers.BooleanField()
    profession_match = serializers.BooleanField()
    existing_offering_id = serializers.UUIDField(allow_null=True)


class DisplayFields(serializers.Serializer):
    name = serializers.CharField(allow_blank=True, allow_null=True)
    name_fa = serializers.CharField(allow_blank=True, allow_null=True)
    description = serializers.CharField(allow_blank=True, allow_null=True)
    description_fa = serializers.CharField(allow_blank=True, allow_null=True)


class PublicOffering(serializers.Serializer):
    id = serializers.UUIDField()
    service_id = serializers.UUIDField()
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    price_tomans = serializers.RegexField(r"\A(?:0|[1-9][0-9]{0,8})\Z")
    price_unit = PriceUnit()
    duration_minutes = serializers.IntegerField()
    configuration_revision = serializers.RegexField(r"\A[1-9][0-9]*\Z")


class PrivateOffering(PublicOffering):
    provider_id = serializers.UUIDField()
    provider_display_name = serializers.CharField(allow_blank=True)
    provider_membership_status = serializers.CharField()
    definition_kind = serializers.ChoiceField(choices=ServiceKind.choices)
    template_slug = serializers.CharField(allow_null=True)
    base_text = DisplayFields()
    overrides = DisplayFields()
    buffer_before_minutes = serializers.IntegerField()
    buffer_after_minutes = serializers.IntegerField()
    is_active = serializers.BooleanField()
    revision = serializers.RegexField(r"\A[1-9][0-9]*\Z")
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class PublicProfession(serializers.Serializer):
    slug = serializers.CharField()
    display_name = serializers.CharField()


class PublicProvider(serializers.Serializer):
    id = serializers.UUIDField()
    display_name = serializers.CharField()
    biography = serializers.CharField(allow_blank=True)
    professions = PublicProfession(many=True)
