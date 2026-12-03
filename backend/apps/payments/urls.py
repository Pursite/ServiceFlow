from django.urls import path

from . import api
from .callbacks import zarinpal_return

app_name = "payments"
urlpatterns = [
    path("me/", api.PaymentHistory.as_view(), name="history"),
    path("me/top-ups/", api.TopUpView.as_view(), name="top_up"),
    path("<uuid:identifier>/", api.PaymentStatus.as_view(), name="status"),
    path("<uuid:identifier>/retry/", api.RetryView.as_view(), name="retry"),
    path(
        "callbacks/zarinpal-v4/<uuid:attempt_id>/<str:token>/",
        zarinpal_return,
        name="zarinpal_return",
    ),
]
