from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework import serializers

from apps.accounts.api.serializers import StrictInput, Text
from apps.catalog.models import SLUG_PATTERN
from apps.common.contacts import iran_business_contact, iran_mobile
from apps.common.iran_identifiers import canonical_digits
from apps.locations.selectors import IRAN

from .models import (
    DeliveryStatus,
    InvitationStatus,
    MedicalBusinessType,
    Mode,
    Role,
    TenantLegalDetails,
)


class Empty(StrictInput):
    pass


class Phone(Text):
    def __init__(self, **kwargs):
        self.normalize = kwargs.pop("normalize", iran_mobile)
        super().__init__(max_length=64, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            return self.normalize(value)
        except ValidationError:
            self.fail("invalid")


class Link(serializers.URLField):
    def to_internal_value(self, data):
        result = super().to_internal_value(data)
        parts = urlsplit(result)
        if parts.scheme not in {"http", "https"} or parts.username or parts.password:
            self.fail("invalid")
        return result


class MedicalSpecialtySlugs(serializers.ListField):
    def __init__(self, **kwargs):
        super().__init__(
            child=serializers.RegexField(SLUG_PATTERN, max_length=80), max_length=100, **kwargs
        )

    def to_internal_value(self, data):
        values = super().to_internal_value(data)
        if len(set(values)) != len(values):
            raise serializers.ValidationError("Supply each specialty once.", code="duplicate")
        return values


class ProfileInput(StrictInput):
    name = Text(max_length=160, required=False)
    category_slug = serializers.RegexField(SLUG_PATTERN, max_length=80, required=False)
    medical_business_type = serializers.ChoiceField(
        choices=MedicalBusinessType.values, allow_null=True, required=False
    )
    medical_specialty_slugs = MedicalSpecialtySlugs(required=False)
    description = Text(max_length=4000, required=False)
    contact_phone = Phone(required=False, normalize=iran_business_contact)
    public_email = serializers.EmailField(required=False, allow_blank=True)
    website = Link(max_length=500, required=False, allow_blank=True)
    social_links = serializers.ListField(child=Link(max_length=500), max_length=10, required=False)

    def validate_social_links(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Duplicate links.", code="duplicate")
        return value


class ModeInput(StrictInput):
    mode = serializers.ChoiceField(choices=Mode.values)


class LocationInput(StrictInput):
    country_code = Text(max_length=2, default=IRAN)
    region_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    city_id = serializers.UUIDField()
    administrative_area_text = Text(max_length=160, required=False, allow_blank=True)
    address = Text(max_length=500)
    address_detail = Text(max_length=250, required=False, allow_blank=True, default="")
    postal_code = Text(max_length=32)
    has_building_number = serializers.BooleanField()
    building_number = Text(max_length=32, required=False, allow_blank=True, default="")
    floor = Text(max_length=32, required=False, allow_blank=True, default="")
    unit = Text(max_length=32, required=False, allow_blank=True, default="")

    def validate_country_code(self, value):
        if value.upper() != IRAN:
            raise serializers.ValidationError("Select Iran.", code="invalid_location")
        return IRAN

    def validate_postal_code(self, value):
        try:
            return canonical_digits(value, 10)
        except ValueError:
            raise serializers.ValidationError(
                "Enter a ten-digit postal code.", code="invalid_postal_code"
            ) from None

    def validate(self, attrs):
        if attrs.get("administrative_area_text"):
            raise serializers.ValidationError(
                {"region_id": ["Select a province."]}, code="invalid_location"
            )
        if type(self.initial_data["has_building_number"]) is not bool or attrs[
            "has_building_number"
        ] != bool(attrs["building_number"]):
            raise serializers.ValidationError(
                {
                    "building_number": [
                        "Enter the building number or indicate that it is unavailable."
                    ]
                },
                code="invalid_building_number",
            )
        return attrs


class LegalDetailsInput(StrictInput):
    legal_type = serializers.ChoiceField(choices=TenantLegalDetails.Type)
    license_number = Text(max_length=80, allow_blank=True, required=False, default="")
    legal_entity_id = Text(max_length=32, allow_blank=True, required=False, default="")

    def validate_license_number(self, value):
        if not value.isprintable() and value:
            raise serializers.ValidationError(
                "Enter a valid business license number.", code="invalid"
            )
        return value

    def validate(self, attrs):
        value = attrs["legal_entity_id"]
        if attrs["legal_type"] == TenantLegalDetails.Type.LEGAL_ENTITY:
            try:
                attrs["legal_entity_id"] = canonical_digits(value, 11)
            except ValueError:
                raise serializers.ValidationError(
                    {"legal_entity_id": ["Enter the legal entity identifier."]},
                    code="invalid_legal_entity_id",
                ) from None
        elif value:
            raise serializers.ValidationError(
                {"legal_entity_id": ["Clear the legal entity identifier."]},
                code="invalid_legal_entity_id",
            )
        return attrs


class LegalDetailsOutput(serializers.Serializer):
    legal_type = serializers.CharField()
    license_number = serializers.CharField(allow_blank=True)
    legal_entity_id = serializers.CharField(allow_blank=True)


class StaffInput(StrictInput):
    display_name = Text(max_length=120, required=False, allow_blank=True)
    biography = Text(max_length=1000, required=False, allow_blank=True)


class ProfessionsInput(StrictInput):
    profession_slugs = serializers.ListField(
        child=serializers.RegexField(SLUG_PATTERN, max_length=80), max_length=100
    )

    def validate_profession_slugs(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Duplicate professions.", code="duplicate")
        return value


class RoleInput(StrictInput):
    role = serializers.ChoiceField(choices=(Role.MANAGER, Role.EMPLOYEE))


class EligibilityInput(StrictInput):
    enabled = serializers.BooleanField()

    def validate_enabled(self, value):
        if type(self.initial_data["enabled"]) is not bool:
            raise serializers.ValidationError("Enter a boolean.", code="invalid")
        return value


class InviteInput(RoleInput):
    phone = Phone()
    locale = serializers.ChoiceField(choices=("en", "fa"), default="en")


class InvitationBatch(StrictInput):
    items = InviteInput(many=True, allow_empty=False, max_length=20)

    def validate_items(self, value):
        if len({item["phone"] for item in value}) != len(value):
            raise serializers.ValidationError(
                "A phone can appear once per batch.", code="duplicate"
            )
        return value


class UploadInput(StrictInput):
    image = serializers.FileField()


class OrderInput(StrictInput):
    image_ids = serializers.ListField(child=serializers.UUIDField(), max_length=6)


class CoverInput(StrictInput):
    image_id = serializers.UUIDField(allow_null=True)


class WorkspaceSummary(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(allow_blank=True)
    mode = serializers.CharField(allow_null=True)
    status = serializers.CharField()
    role = serializers.CharField()
    membership_id = serializers.UUIDField()


class ContactProfile(serializers.Serializer):
    description = serializers.CharField(allow_blank=True)
    contact_phone = serializers.CharField(allow_blank=True)
    public_email = serializers.EmailField(allow_blank=True)
    website = serializers.URLField(allow_blank=True)
    social_links = serializers.ListField(child=serializers.URLField())


class LocationOutput(serializers.Serializer):
    country_code = serializers.CharField()
    country_name = serializers.CharField()
    region_id = serializers.IntegerField(allow_null=True)
    administrative_area = serializers.CharField()
    administrative_area_source = serializers.ChoiceField(choices=("catalog", "provided"))
    city_id = serializers.UUIDField()
    city_name = serializers.CharField()
    address = serializers.CharField()
    address_detail = serializers.CharField(allow_blank=True)
    postal_code = serializers.CharField(allow_blank=True)


class SettingsOutput(serializers.Serializer):
    operational_timezone = serializers.CharField(allow_null=True)


class PrivateLocationOutput(LocationOutput, SettingsOutput):
    has_building_number = serializers.BooleanField(allow_null=True)
    building_number = serializers.CharField(allow_blank=True)
    floor = serializers.CharField(allow_blank=True)
    unit = serializers.CharField(allow_blank=True)


class TenantDetail(WorkspaceSummary, ContactProfile):
    category_slug = serializers.CharField(allow_null=True)
    location = PrivateLocationOutput(allow_null=True)
    moderation_code = serializers.CharField(allow_blank=True)
    moderation_note = serializers.CharField(allow_blank=True)
    revision = serializers.IntegerField()
    registration_completed_at = serializers.DateTimeField(allow_null=True)
    capabilities = serializers.ListField(child=serializers.CharField())

    medical_business_type = serializers.ChoiceField(
        choices=MedicalBusinessType.values, allow_null=True
    )
    medical_specialty_slugs = serializers.ListField(child=serializers.CharField())


class ProgressOutput(serializers.Serializer):
    missing_fields = serializers.ListField(child=serializers.CharField())
    location_needs_confirmation = serializers.BooleanField()
    completed_at = serializers.DateTimeField(allow_null=True)
    status = serializers.CharField()
    can_complete = serializers.BooleanField()
    can_submit = serializers.BooleanField()
    owner_identity_status = serializers.CharField(required=False)
    legal_details_complete = serializers.BooleanField(required=False)


class MemberOutput(serializers.Serializer):
    id = serializers.UUIDField()
    role = serializers.CharField()
    status = serializers.CharField()
    activated_at = serializers.DateTimeField()
    deactivated_at = serializers.DateTimeField(allow_null=True)
    display_name = serializers.CharField(source="staff.display_name", allow_blank=True)
    biography = serializers.CharField(source="staff.biography", allow_blank=True)
    is_provider_enabled = serializers.BooleanField(source="staff.is_provider_enabled")
    profession_slugs = serializers.SerializerMethodField()

    def get_profession_slugs(self, member) -> list[str]:
        return [profession.slug for profession in member.staff.professions.all()]


class ManagedInvitationOutput(serializers.Serializer):
    id = serializers.UUIDField()
    role = serializers.CharField(source="requested_role")
    status = serializers.SerializerMethodField()
    masked_destination = serializers.SerializerMethodField()
    delivery_status = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    resolved_at = serializers.DateTimeField(allow_null=True)

    def get_status(self, invitation) -> str:
        if (
            invitation.status == InvitationStatus.PENDING
            and invitation.expires_at <= timezone.now()
        ):
            return InvitationStatus.EXPIRED
        return invitation.status

    def get_delivery_status(self, invitation) -> str:
        status = invitation.delivery_status
        if invitation.status == InvitationStatus.PENDING and status in (
            DeliveryStatus.AWAITING,
            DeliveryStatus.QUEUED,
        ):
            if invitation.expires_at <= timezone.now():
                return DeliveryStatus.EXPIRED
            from .invitations import can_accept

            if not can_accept(invitation.tenant):
                return "AWAITING_APPROVAL"
        return status

    def get_masked_destination(self, invitation) -> str:
        return f"••••••{invitation.destination_tail}" if invitation.destination_tail else ""


class PersonalInvitationOutput(serializers.Serializer):
    id = serializers.UUIDField()
    tenant_id = serializers.UUIDField()
    tenant_name = serializers.CharField(source="tenant.name")
    role = serializers.CharField(source="requested_role")
    expires_at = serializers.DateTimeField()
    can_accept = serializers.SerializerMethodField()

    def get_can_accept(self, invitation) -> bool:
        from .invitations import can_accept

        return can_accept(invitation.tenant)


class ImageOutput(serializers.Serializer):
    id = serializers.UUIDField()
    position = serializers.IntegerField()
    is_cover = serializers.BooleanField()
    width = serializers.IntegerField(source="media_object.width")
    height = serializers.IntegerField(source="media_object.height")
    content_url = serializers.CharField()


class AuditOutput(serializers.Serializer):
    id = serializers.IntegerField()
    event_type = serializers.CharField()
    target_id = serializers.UUIDField(allow_null=True)
    correlation_id = serializers.UUIDField()
    created_at = serializers.DateTimeField()
    metadata = serializers.DictField()


class PublicBusiness(ContactProfile):
    id = serializers.UUIDField()
    name = serializers.CharField()
    category_slug = serializers.CharField()
    category_name = serializers.CharField()
    location = LocationOutput()
    images = ImageOutput(many=True)
    cover_image = ImageOutput(allow_null=True)
    profession_slugs = serializers.ListField(child=serializers.CharField())


class ShowcaseCard(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    category = serializers.CharField()
    city = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    cover_url = serializers.CharField(allow_null=True)
    cover_width = serializers.IntegerField(allow_null=True)
    cover_height = serializers.IntegerField(allow_null=True)
    is_demo = serializers.BooleanField()
