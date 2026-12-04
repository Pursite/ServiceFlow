from django.urls import path

from .api import Report, ReportHistory

urlpatterns = [
    path("reports/me/customer/", Report.as_view(), name="report-customer"),
    path("reports/me/customer/history/", ReportHistory.as_view(), name="report-customer-history"),
    path("reports/me/provider/", Report.as_view(mode="provider"), name="report-provider"),
    path(
        "reports/me/provider/history/",
        ReportHistory.as_view(mode="provider"),
        name="report-provider-history",
    ),
    path("tenants/<uuid:tenant_id>/reports/", Report.as_view(mode="tenant"), name="report-tenant"),
    path(
        "tenants/<uuid:tenant_id>/reports/history/",
        ReportHistory.as_view(mode="tenant"),
        name="report-tenant-history",
    ),
]
