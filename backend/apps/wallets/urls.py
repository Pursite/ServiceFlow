from django.urls import path

from . import api

patterns = [
    path("transactions/", api.History.as_view(), name="transactions"),
    path("compensations/", api.Obligations.as_view(), name="compensations"),
    path("notices/", api.Notices.as_view(), name="notices"),
]
urlpatterns = [
    path("", api.PersonalSummary.as_view(), name="summary"),
    *patterns,
]
tenant_patterns = [
    path("", api.TenantSummary.as_view(), name="summary"),
    *patterns,
    path("compensations/<uuid:obligation_id>/settle/", api.Settle.as_view(), name="settle"),
]
