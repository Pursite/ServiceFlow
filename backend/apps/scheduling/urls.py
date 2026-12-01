from django.urls import path

from . import api

app_name = "scheduling"
urlpatterns = [
    path("policy/", api.PolicyView.as_view(), name="policy"),
    path("weekly/", api.WeeklyView.as_view(), name="weekly"),
    path("overrides/", api.OverrideList.as_view(), name="overrides"),
    path("overrides/<str:date>/", api.OverrideView.as_view(), name="override"),
    path("blocks/", api.BlockList.as_view(), name="blocks"),
    path("blocks/<uuid:key>/", api.BlockView.as_view(), name="block"),
]
