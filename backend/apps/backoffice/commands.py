import json

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounts import owner_auth, support
from apps.accounts.api.support import strict_data
from apps.accounts.models import (
    OwnerCommandReceipt,
    PlatformSupportGrant,
    SupportAssignmentPreference,
    SupportGrantStatus,
)
from apps.accounts.services import owner_identity
from apps.accounts.services.errors import AccountError
from apps.tenants import payout, services
from apps.tenants.api import api_exception, idempotency_key, query_params, revision
from apps.tenants.models import Membership, Role, Tenant
from apps.tickets.assignment import reassign

from .authentication import OwnerAPI
from .session_api import FreshCredentials


class TenantCommandInput(serializers.Serializer):
    decision = serializers.CharField(max_length=16)
    reason = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    reauth = FreshCredentials()


class ModerationInput(TenantCommandInput):
    decision = serializers.ChoiceField(choices=("approve", "reject", "suspend", "restore"))
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class IdentityInput(TenantCommandInput):
    decision = serializers.ChoiceField(choices=("approve", "reject"))


class OwnerPayoutDecisionInput(TenantCommandInput):
    decision = serializers.ChoiceField(choices=("VERIFIED", "REJECTED"))
    evidence_sheba = serializers.CharField(
        max_length=64, write_only=True, required=False, default=""
    )


class GrantInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=SupportGrantStatus.values)
    reauth = FreshCredentials()


class AssignmentAvailabilityInput(serializers.Serializer):
    accepting_tickets = serializers.BooleanField()


class AssignmentInput(serializers.Serializer):
    support_member_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    reauth = FreshCredentials()


class CommandOutput(serializers.Serializer):
    status = serializers.CharField(required=False)
    revision = serializers.IntegerField(required=False)
    reviewed_at = serializers.DateTimeField(required=False, allow_null=True)
    updated_at = serializers.DateTimeField(required=False, allow_null=True)
    accepting_tickets = serializers.BooleanField(required=False)


class AssignmentOutput(serializers.Serializer):
    ticket_id = serializers.UUIDField()
    assignment = serializers.DictField()
    assignment_revision = serializers.IntegerField()
    assigned_at = serializers.DateTimeField()


class CommandReplay(Exception):
    def __init__(self, value):
        self.value = value


def match_revision(request):
    expected = revision(request)
    if expected is None:
        raise AccountError("revision_required", 428)
    return expected


@sensitive_variables()
@transaction.atomic
def execute(request, operation, target, expected, key, data, credentials):
    signed_terms = salted_hmac(
        "serviceflow.backoffice.command.v1",
        json.dumps([operation, str(target), expected, data], sort_keys=True),
        algorithm="sha256",
    ).hexdigest()

    def authorize(owner):
        owner_auth.require_session(request, owner=owner, lock=True)
        prior = OwnerCommandReceipt.objects.filter(owner=owner, key=key).first()
        if prior is not None:
            if not constant_time_compare(prior.fingerprint, signed_terms):
                raise AccountError("idempotency_conflict", 409)
            raise CommandReplay(prior.result)
        owner_auth.fresh(request, owner, credentials)

    if operation == "moderation":
        reasons = ("incomplete", "address", "public_content", "policy")
        reason = data["reason"]
        if (reason and reason not in reasons) or (
            not reason and data["decision"] in ("reject", "suspend")
        ):
            raise AccountError("validation_error", 400)
        row = services.moderate(
            request.user, target, revision=expected, authorize=authorize, **data
        )
    elif operation == "owner-identity-review":
        member = get_object_or_404(Membership, tenant_id=target, role=Role.OWNER)
        row = owner_identity.review(
            request.user, member.user_id, expected, authorize=authorize, **data
        )
    elif operation == "payout-review":
        row = payout.review(request.user, target, expected, authorize=authorize, **data)
    else:
        row = support.set_grant(
            request.user,
            target,
            data["status"],
            credentials["password"],
            expected=expected,
            authorize=authorize,
        )
    result = dict(CommandOutput(row).data)
    OwnerCommandReceipt.objects.create(
        owner=request.user,
        key=key,
        fingerprint=signed_terms,
        result=result,
        created_at=support.now_db(),
    )
    return result


class HighRiskCommand(OwnerAPI):
    operation = ""
    input_class = TenantCommandInput

    def get_serializer_class(self):
        return self.input_class

    def get_exception_handler(self):
        return api_exception

    @extend_schema(responses=CommandOutput)
    @sensitive_variables()
    def post(self, request, identifier):
        query_params(request)
        if self.operation == "moderation":
            get_object_or_404(Tenant.objects.only("pk"), pk=identifier)
        data = strict_data(request, self.input_class)
        credentials = data.pop("reauth")
        try:
            result = execute(
                request,
                self.operation,
                identifier,
                match_revision(request),
                idempotency_key(request),
                data,
                credentials,
            )
        except CommandReplay as replay:
            result = replay.value
        return Response(result)


class Availability(OwnerAPI):
    @extend_schema(request=AssignmentAvailabilityInput, responses=CommandOutput)
    def post(self, request, identifier):
        query_params(request)
        data = strict_data(request, AssignmentAvailabilityInput)
        expected = match_revision(request)
        with transaction.atomic():
            owner_auth.require_session(request, lock=True)
            grant = get_object_or_404(
                PlatformSupportGrant.objects.select_for_update(), pk=identifier
            )
            preference = SupportAssignmentPreference.objects.filter(grant=grant).first()
            if expected != (preference.revision if preference else 0):
                raise AccountError("stale_revision", 412)
            if preference is None:
                preference = SupportAssignmentPreference(grant=grant)
            elif preference.accepting_tickets != data["accepting_tickets"]:
                preference.revision += 1
            preference.accepting_tickets = data["accepting_tickets"]
            preference.save()
            return Response(CommandOutput(preference).data)


class Assignment(OwnerAPI):
    @extend_schema(request=AssignmentInput, responses=AssignmentOutput)
    @sensitive_variables()
    def post(self, request, ticket_id):
        query_params(request)
        data = strict_data(request, AssignmentInput)
        try:
            event = reassign(
                request,
                ticket_id,
                data["support_member_id"],
                match_revision(request),
                idempotency_key(request),
                data["reauth"],
                request.private_request_id,
            )
        except IntegrityError as failure:
            constraint = getattr(getattr(failure.__cause__, "diag", None), "constraint_name", None)
            if constraint != "tickets_assignment_closed":
                raise
            raise AccountError("ticket_closed", 409) from None
        return Response(
            AssignmentOutput(
                {
                    "ticket_id": event.ticket_id,
                    "assignment": {"account_id": event.next_grant_id},
                    "assignment_revision": event.revision,
                    "assigned_at": event.occurred_at,
                }
            ).data
        )
