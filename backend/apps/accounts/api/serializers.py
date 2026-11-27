from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers

from ..identity import normalize_email_address, normalize_phone_number
from ..models import PUBLIC_REAUTH_PURPOSES, ProofPurpose


class StrictInput(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = data.keys() - self.fields.keys()
            if unknown:
                raise serializers.ValidationError(
                    {"non_field_errors": ["Unknown request field."]}, code="unknown_field"
                )
        return super().to_internal_value(data)


class Text(serializers.CharField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class Email(Text):
    def __init__(self, **kwargs):
        super().__init__(max_length=254, **kwargs)

    def to_internal_value(self, data):
        try:
            return normalize_email_address(super().to_internal_value(data))
        except ValidationError:
            raise serializers.ValidationError(
                "Enter a valid email address.", code="invalid_email"
            ) from None


class Phone(Text):
    def __init__(self, **kwargs):
        super().__init__(max_length=64, **kwargs)

    def to_internal_value(self, data):
        try:
            return normalize_phone_number(super().to_internal_value(data))
        except ValidationError:
            raise serializers.ValidationError(
                "Enter a valid phone number.", code="invalid_phone"
            ) from None


def password():
    return Text(max_length=128, trim_whitespace=False, write_only=True)


class ConfirmedPasswordInput(StrictInput):
    confirm_password = password()
    password_field = "new_password"

    @sensitive_variables()
    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.pop("confirm_password") != attrs[self.password_field]:
            raise serializers.ValidationError(
                {"confirm_password": ["The passwords do not match."]}, code="password_mismatch"
            )
        return attrs


def proof():
    return serializers.RegexField(r"\A[A-Za-z0-9_-]{43}\Z", trim_whitespace=False, write_only=True)


class EmptyInput(StrictInput):
    pass


class LocalizedInput(StrictInput):
    locale = serializers.ChoiceField(choices=("en", "fa"), default="en")


class EmailStartInput(LocalizedInput):
    email = Email()


class EmailRegistrationInput(ConfirmedPasswordInput):
    email = Email()
    password = password()
    password_field = "password"


class PhoneStartInput(LocalizedInput):
    phone_number = Phone()


class VerifyInput(StrictInput):
    challenge_id = serializers.UUIDField()
    code = serializers.RegexField(r"\A[0-9]{6}\Z", trim_whitespace=False, write_only=True)

    def validate_code(self, value):
        if not isinstance(self.initial_data["code"], str):
            raise serializers.ValidationError("Enter a six-digit string.", code="invalid_code")
        return value


class ResendInput(StrictInput):
    challenge_id = serializers.UUIDField()


class EmailFlowVerifyInput(VerifyInput):
    email = Email()
    flow_id = serializers.UUIDField()


class EmailFlowResendInput(ResendInput):
    email = Email()
    flow_id = serializers.UUIDField()


class EmailReclaimVerifyInput(ConfirmedPasswordInput, EmailFlowVerifyInput):
    new_password = password()


class PhoneFlowVerifyInput(VerifyInput):
    phone_number = Phone()
    flow_id = serializers.UUIDField()


class PhoneFlowResendInput(ResendInput):
    phone_number = Phone()
    flow_id = serializers.UUIDField()


class EmailLoginInput(StrictInput):
    email = Email()
    password = password()


class ProfileUpdateInput(StrictInput):
    first_name = Text(max_length=150, required=False, allow_blank=True)
    last_name = Text(max_length=150, required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide at least one name field.")
        return attrs


class ProfileResponse(serializers.Serializer):
    email = serializers.EmailField(allow_null=True)
    phone_number = serializers.CharField(allow_null=True)
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    has_verified_email = serializers.BooleanField()
    has_verified_phone = serializers.BooleanField()
    has_usable_password = serializers.BooleanField()
    profile_complete = serializers.BooleanField(source="is_profile_complete")


class PhoneChangeStartInput(PhoneStartInput):
    proof = proof()


class PhoneChangeVerifyInput(VerifyInput):
    phone_number = Phone()


class PhoneChangeResendInput(ResendInput):
    phone_number = Phone()


class EmailChangeInput(StrictInput):
    email = Email()
    current_password = password()


class EmailOwnershipStartInput(LocalizedInput):
    current_password = password()


class PasswordReauthInput(StrictInput):
    purpose = serializers.ChoiceField(choices=(ProofPurpose.CHANGE_PHONE,))
    current_password = password()


class PhoneReauthStartInput(LocalizedInput):
    purpose = serializers.ChoiceField(choices=PUBLIC_REAUTH_PURPOSES)


class PhoneReauthVerifyInput(VerifyInput):
    purpose = serializers.ChoiceField(choices=PUBLIC_REAUTH_PURPOSES)


class PhoneReauthResendInput(ResendInput):
    purpose = serializers.ChoiceField(choices=PUBLIC_REAUTH_PURPOSES)


class PasswordSetInput(ConfirmedPasswordInput):
    proof = proof()
    new_password = password()


class PasswordChangeInput(ConfirmedPasswordInput):
    current_password = password()
    new_password = password()


class RecoveryContact(StrictInput):
    channel = serializers.ChoiceField(choices=("email", "sms"))
    email = Email(required=False)
    phone_number = Phone(required=False)

    def validate(self, attrs):
        required = "email" if attrs["channel"] == "email" else "phone_number"
        if attrs.keys() & {"email", "phone_number"} != {required}:
            raise serializers.ValidationError("Provide exactly the selected contact.")
        return attrs


class RecoveryStartInput(RecoveryContact, LocalizedInput):
    pass


class RecoveryVerifyInput(RecoveryContact, VerifyInput):
    flow_id = serializers.UUIDField()


class RecoveryCompleteInput(ConfirmedPasswordInput):
    channel = serializers.ChoiceField(choices=("email", "sms"))
    proof = proof()
    flow_id = serializers.UUIDField()
    new_password = password()


class RecoveryResendInput(RecoveryContact, ResendInput):
    flow_id = serializers.UUIDField()


class RecoveryOptionsResponse(serializers.Serializer):
    email_available = serializers.BooleanField()
    phone_available = serializers.BooleanField()


class CsrfResponse(serializers.Serializer):
    csrf_token = serializers.CharField()


class SessionResponse(serializers.Serializer):
    state = serializers.ChoiceField(choices=("anonymous", "authenticated"))
    profile_complete = serializers.BooleanField(allow_null=True)


class QueuedResponse(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    expires_in = serializers.IntegerField()


class FlowResponse(QueuedResponse):
    flow_id = serializers.UUIDField()


class ProofResponse(serializers.Serializer):
    proof = serializers.CharField()
    expires_in = serializers.IntegerField()


class ErrorField(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()


class ErrorDetail(ErrorField):
    fields = serializers.DictField(child=ErrorField(many=True), required=False)


class ErrorResponse(serializers.Serializer):
    error = ErrorDetail()
