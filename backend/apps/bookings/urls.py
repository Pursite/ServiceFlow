from django.urls import path

from apps.payments.api import BookingCheckout

from . import api

app_name = "bookings"

urlpatterns = [
    path("me/customer/", api.CustomerHistory.as_view(), name="customer_history"),
    path("me/provider/", api.ProviderHistory.as_view(), name="provider_history"),
    path("<uuid:booking_id>/checkout/", BookingCheckout.as_view(), name="checkout"),
    path("<uuid:booking_id>/", api.DetailView.as_view(), name="booking"),
    path(
        "<uuid:booking_id>/release/",
        api.AppointmentAction.as_view(action="release"),
        name="release",
    ),
    path(
        "<uuid:booking_id>/cancel/", api.AppointmentAction.as_view(action="cancel"), name="cancel"
    ),
    path("<uuid:booking_id>/change-requests/", api.ChangeView.as_view(), name="changes"),
    path(
        "<uuid:booking_id>/change-requests/<uuid:change_id>/decision/",
        api.ChangeDecision.as_view(),
        name="decision",
    ),
    path(
        "<uuid:booking_id>/change-requests/<uuid:change_id>/withdraw/",
        api.ChangeWithdraw.as_view(),
        name="withdraw",
    ),
]
