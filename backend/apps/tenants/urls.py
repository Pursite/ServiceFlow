from django.urls import include, path

from apps.bookings import api as booking_api
from apps.catalog.api.offering_urls import public_patterns
from apps.payments.api import PaymentHistory, TopUpView
from apps.scheduling.api import AvailabilityView
from apps.wallets.api import PayoutAccount
from apps.wallets.urls import tenant_patterns as wallet_patterns

from . import api

app_name = "tenants"
urlpatterns = [
    path("<uuid:tenant_id>/payments/", PaymentHistory.as_view(), name="payment_history"),
    path("<uuid:tenant_id>/payments/top-ups/", TopUpView.as_view(), name="wallet_top_up"),
    *public_patterns,
    path("<uuid:tenant_id>/wallet/", include((wallet_patterns, "tenant-wallet"))),
    path("<uuid:tenant_id>/payout-account/", PayoutAccount.as_view(), name="payout_account"),
    path(
        "<uuid:tenant_id>/providers/<uuid:provider_id>/holds/",
        booking_api.HoldView.as_view(),
        name="booking_hold",
    ),
    path("<uuid:tenant_id>/bookings/", booking_api.TenantHistory.as_view(), name="booking_history"),
    path(
        "<uuid:tenant_id>/bookings/<uuid:booking_id>/recovery-cancellation/",
        booking_api.RecoveryView.as_view(),
        name="booking_recovery",
    ),
    path("<uuid:tenant_id>/scheduling/me/", include("apps.scheduling.urls")),
    path(
        "<uuid:tenant_id>/providers/<uuid:provider_id>/availability/",
        AvailabilityView.as_view(),
        name="availability",
    ),
    path("directory/", api.Directory.as_view(), name="directory"),
    path("<uuid:tenant_id>/catalog/", include("apps.catalog.api.offering_urls")),
    path("me/workspaces/", api.WorkspaceList.as_view(), name="workspaces"),
    path("me/invitations/", api.PersonalInvitations.as_view(), name="personal_invitations"),
    path("me/invitations/<uuid:invitation_id>/accept/", api.Accept.as_view(), name="accept"),
    path("me/invitations/<uuid:invitation_id>/decline/", api.Decline.as_view(), name="decline"),
    path("drafts/", api.Draft.as_view(), name="draft"),
    path("public/<uuid:tenant_id>/", api.PublicDetail.as_view(), name="public_detail"),
    path(
        "public/<uuid:tenant_id>/images/<uuid:image_id>/content/",
        api.PublicImage.as_view(),
        name="public_image",
    ),
    path("<uuid:tenant_id>/", api.Detail.as_view(), name="detail"),
    path("<uuid:tenant_id>/onboarding/", api.Progress.as_view(), name="onboarding"),
    path("<uuid:tenant_id>/profile/", api.Profile.as_view(), name="profile"),
    path("<uuid:tenant_id>/mode/", api.ModeView.as_view(), name="mode"),
    path("<uuid:tenant_id>/location/", api.Location.as_view(), name="location"),
    path("<uuid:tenant_id>/legal-details/", api.LegalDetails.as_view(), name="legal_details"),
    path("<uuid:tenant_id>/settings/", api.SettingsView.as_view(), name="settings"),
    path(
        "<uuid:tenant_id>/registration/complete/",
        api.Lifecycle.as_view(command="complete"),
        name="complete",
    ),
    path(
        "<uuid:tenant_id>/moderation/submit/",
        api.Lifecycle.as_view(command="submit"),
        name="submit",
    ),
    path("<uuid:tenant_id>/archive/", api.Lifecycle.as_view(command="archive"), name="archive"),
    path("<uuid:tenant_id>/members/", api.Members.as_view(), name="members"),
    path("<uuid:tenant_id>/members/me/leave/", api.Leave.as_view(), name="leave"),
    path("<uuid:tenant_id>/members/<uuid:member_id>/", api.Member.as_view(), name="member"),
    path(
        "<uuid:tenant_id>/members/<uuid:member_id>/professional-profile/",
        api.ProfessionalProfile.as_view(),
        name="professional_profile",
    ),
    path(
        "<uuid:tenant_id>/members/<uuid:member_id>/provider-eligibility/",
        api.Provider.as_view(),
        name="provider",
    ),
    path(
        "<uuid:tenant_id>/members/<uuid:member_id>/professions/",
        api.Professions.as_view(),
        name="professions",
    ),
    path("<uuid:tenant_id>/members/<uuid:member_id>/role/", api.TeamRole.as_view(), name="role"),
    path(
        "<uuid:tenant_id>/members/<uuid:member_id>/deactivate/",
        api.Deactivate.as_view(),
        name="deactivate",
    ),
    path("<uuid:tenant_id>/invitations/", api.ManagedInvitations.as_view(), name="invitations"),
    path(
        "<uuid:tenant_id>/invitations/<uuid:invitation_id>/revoke/",
        api.Revoke.as_view(),
        name="revoke",
    ),
    path(
        "<uuid:tenant_id>/invitations/<uuid:invitation_id>/resend/",
        api.Resend.as_view(),
        name="resend",
    ),
    path("<uuid:tenant_id>/images/", api.Images.as_view(), name="images"),
    path("<uuid:tenant_id>/images/order/", api.ImageOrder.as_view(), name="image_order"),
    path("<uuid:tenant_id>/images/cover/", api.ImageCover.as_view(), name="image_cover"),
    path("<uuid:tenant_id>/images/<uuid:image_id>/", api.ImageItem.as_view(), name="image"),
    path(
        "<uuid:tenant_id>/images/<uuid:image_id>/content/",
        api.PrivateImage.as_view(),
        name="private_image",
    ),
    path("<uuid:tenant_id>/audit/", api.Audit.as_view(), name="audit"),
]
