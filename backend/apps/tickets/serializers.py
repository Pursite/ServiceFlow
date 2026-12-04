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


class TicketStateOutput(serializers.Serializer):
    status = serializers.ChoiceField(choices=Status.values)
    revision = serializers.IntegerField()
    last_message_at = serializers.DateTimeField(allow_null=True)
    last_support_reply_at = serializers.DateTimeField(allow_null=True)
    auto_close_at = serializers.DateTimeField(allow_null=True)
    timeout_hours = serializers.IntegerField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    closure_reason = serializers.ChoiceField(choices=("INACTIVITY", "MANUAL"), allow_null=True)
    evaluated_at = serializers.DateTimeField()
    can_reply = serializers.BooleanField()


class TicketDetailOutput(TicketOutput, TicketStateOutput):
    pass


class ReplyInput(serializers.Serializer):
    body = serializers.CharField(max_length=32_768, trim_whitespace=False)


class MessageOutput(serializers.Serializer):
    id = serializers.UUIDField()
    author_role = serializers.ChoiceField(choices=("CUSTOMER", "SUPPORT"))
    body = serializers.CharField()
    created_at = serializers.DateTimeField()


class SupportMessageOutput(MessageOutput):
    author_id = serializers.IntegerField()


class ReplyOutput(serializers.Serializer):
    message = MessageOutput()
    ticket_state = TicketStateOutput()


class SupportReplyOutput(ReplyOutput):
    message = SupportMessageOutput()


class DeadlineInput(serializers.Serializer):
    hours = serializers.IntegerField(min_value=3, max_value=24)
    support_reply_at = serializers.DateTimeField()

    def to_internal_value(self, data):
        if type(data.get("hours")) is not int:
            raise serializers.ValidationError({"hours": ["Supply an integer duration."]})
        return super().to_internal_value(data)


class QueueTicketOutput(serializers.Serializer):
    id = serializers.UUIDField()
    category = serializers.ChoiceField(choices=Category.values)
    status = serializers.ChoiceField(choices=Status.values)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
