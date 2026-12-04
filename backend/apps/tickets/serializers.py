from rest_framework import serializers

from .models import Category, Status
from .policy import description


class Submission(serializers.Serializer):
    category = serializers.ChoiceField(choices=Category.values)
    description = serializers.CharField(trim_whitespace=False)
    image = serializers.FileField(required=False)

    def validate_description(self, value):
        try:
            return description(value)
        except ValueError as error:
            raise serializers.ValidationError("Invalid description.", code=str(error)) from None


class AttachmentOutput(serializers.Serializer):
    url = serializers.CharField()
    content_type = serializers.CharField()
    byte_size = serializers.IntegerField()


class TicketOutput(serializers.Serializer):
    id = serializers.UUIDField()
    category = serializers.ChoiceField(choices=Category.values)
    description = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.values)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    attachment = AttachmentOutput(allow_null=True)
