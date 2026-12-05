from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts.support import require_session
from apps.common.private_api import PrivateAPI
from apps.reports.platform import support_workspace
from apps.tenants.api import query_params
from apps.tickets import conversation_api
from apps.tickets.policy import now_db


class WorkspaceOutput(serializers.Serializer):
    evaluated_at = serializers.DateTimeField()
    assigned_active = serializers.IntegerField()
    unanswered = serializers.IntegerField()
    needs_follow_up = serializers.IntegerField()
    approaching_deadline = serializers.IntegerField()
    recently_closed = serializers.IntegerField()
    unread_count = serializers.IntegerField()


class SupportWorkspace(PrivateAPI):
    @extend_schema(responses=WorkspaceOutput)
    def get(self, request):
        query_params(request)
        conversation_api.services_budget(request, "read")
        with transaction.atomic():
            actor, grant, _ = require_session(request)
            return Response(support_workspace(actor, grant, now_db()))
