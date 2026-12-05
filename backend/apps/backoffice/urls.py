from django.urls import path
from rest_framework.permissions import IsAuthenticated

from apps.reports.performance import OwnerPerformance
from apps.tickets import conversation_api as tickets

from . import commands, directories, session_api
from .authentication import OwnerAuthentication

owner = {
    "authentication_classes": (OwnerAuthentication,),
    "permission_classes": (IsAuthenticated,),
}

urlpatterns = [
    path("session/login/", session_api.Login.as_view(), name="backoffice-owner-login"),
    path("session/", session_api.Session.as_view(), name="backoffice-owner-session"),
    path("session/logout/", session_api.Logout.as_view(), name="backoffice-owner-logout"),
    path("dashboard/", directories.Dashboard.as_view(), name="backoffice-owner-dashboard"),
    path(
        "tickets/",
        tickets.SupportQueue.as_view(owner=True, **owner),
        name="backoffice-owner-tickets",
    ),
    path(
        "tickets/<uuid:ticket_id>/",
        tickets.SupportDetail.as_view(owner=True, **owner),
        name="backoffice-owner-ticket",
    ),
    path(
        "tickets/<uuid:ticket_id>/attachment/",
        tickets.SupportAttachment.as_view(owner=True, **owner),
        name="backoffice-owner-ticket-attachment",
    ),
    path(
        "tickets/<uuid:ticket_id>/messages/",
        tickets.Messages.as_view(
            owner=True, serializer_class=tickets.serializers.SupportMessageOutput, **owner
        ),
        name="backoffice-owner-ticket-messages",
    ),
    path(
        "tickets/<uuid:ticket_id>/review/",
        tickets.SupportTransition.as_view(owner=True, action="review", **owner),
        name="backoffice-owner-ticket-review",
    ),
    path(
        "tickets/<uuid:ticket_id>/close/",
        tickets.SupportTransition.as_view(owner=True, action="close", **owner),
        name="backoffice-owner-ticket-close",
    ),
    path(
        "tickets/<uuid:ticket_id>/deadline/",
        tickets.ExtendDeadline.as_view(backoffice_owner=True, **owner),
        name="backoffice-owner-ticket-deadline",
    ),
    path(
        "tickets/<uuid:ticket_id>/assignment/",
        commands.Assignment.as_view(),
        name="backoffice-owner-ticket-assignment",
    ),
    path(
        "support/performance/",
        OwnerPerformance.as_view(workspace=True, **owner),
        name="backoffice-owner-performance",
    ),
    path(
        "support/history/",
        OwnerPerformance.as_view(kind="history", workspace=True, **owner),
        name="backoffice-owner-support-history",
    ),
    path(
        "support/history/<uuid:ticket_id>/conversation/",
        OwnerPerformance.as_view(kind="detail", workspace=True, **owner),
        name="backoffice-owner-performance-conversation",
    ),
    path(
        "tenants/<uuid:identifier>/moderation/",
        commands.HighRiskCommand.as_view(
            operation="moderation", input_class=commands.ModerationInput
        ),
        name="backoffice-owner-moderation",
    ),
    path(
        "tenants/<uuid:identifier>/owner-identity-review/",
        commands.HighRiskCommand.as_view(
            operation="owner-identity-review", input_class=commands.IdentityInput
        ),
        name="backoffice-owner-identity-review",
    ),
    path(
        "tenants/<uuid:identifier>/payout-review/",
        commands.HighRiskCommand.as_view(
            operation="payout-review", input_class=commands.OwnerPayoutDecisionInput
        ),
        name="backoffice-owner-payout-review",
    ),
    path(
        "tenants/<uuid:identifier>/images/<uuid:image_id>/",
        directories.TenantImage.as_view(),
        name="backoffice-owner-tenant-image",
    ),
    path(
        "support-members/<int:identifier>/grant/",
        commands.HighRiskCommand.as_view(operation="grant", input_class=commands.GrantInput),
        name="backoffice-owner-grant",
    ),
    path(
        "support-members/<int:identifier>/availability/",
        commands.Availability.as_view(),
        name="backoffice-owner-availability",
    ),
]
for resource in ("customers", "tenants", "bookings", "payments", "wallets", "support-members"):
    kind = "int" if resource in ("customers", "support-members") else "uuid"
    urlpatterns += [
        path(
            f"{resource}/",
            directories.Directory.as_view(kind=resource),
            name=f"backoffice-owner-{resource}",
        ),
        path(
            f"{resource}/<{kind}:identifier>/",
            directories.DirectoryDetail.as_view(kind=resource),
            name=f"backoffice-owner-{resource}-detail",
        ),
        path(
            f"{resource}/<{kind}:identifier>/records/<slug:resource>/",
            directories.Related.as_view(kind=resource),
            name=f"backoffice-owner-{resource}-records",
        ),
    ]
