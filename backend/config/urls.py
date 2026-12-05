"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path, re_path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from apps.backoffice.workspace import SupportWorkspace
from apps.tickets.conversation_api import OwnerExtendDeadline
from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView

from .views import development_spa, landing, localized_landing, robots, set_language, sitemap

handler400 = "config.views.bad_request"
handler403 = "config.views.permission_denied"
handler404 = "config.views.not_found"
handler500 = "config.views.server_error"

urlpatterns = [
    path("language/", set_language, name="set-language"),
    path("", landing, name="landing"),
    path("fa/", localized_landing, {"language": "fa"}, name="landing-fa"),
    path("en/", localized_landing, {"language": "en"}, name="landing-en"),
    path("robots.txt", robots, name="robots"),
    path("sitemap.xml", sitemap, name="sitemap"),
    path("admin/", admin.site.urls),
    path("api/v1/backoffice/owner/", include("apps.backoffice.urls")),
    path("api/v1/support/workspace/", SupportWorkspace.as_view(), name="support-workspace"),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("api/v1/", include("apps.reports.urls")),
    path("api/v1/", include("apps.reports.performance")),
    path("api/v1/", include("apps.reports.support")),
    path("api/v1/account/", include("apps.accounts.api.urls")),
    path("api/v1/catalog/", include("apps.catalog.api.urls")),
    path("api/v1/locations/", include("apps.locations.api.urls")),
    path("api/v1/wallets/me/", include(("apps.wallets.urls", "wallets"))),
    path("api/v1/tickets/", include("apps.tickets.urls")),
    path("api/v1/support/", include("apps.accounts.api.support")),
    path("api/v1/support/", include("apps.tickets.conversation_api")),
    path(
        "api/v1/owner/tickets/<uuid:ticket_id>/deadline/",
        OwnerExtendDeadline.as_view(),
        name="owner-ticket-deadline",
    ),
    path("api/v1/payments/", include("apps.payments.urls")),
    path("api/v1/bookings/", include("apps.bookings.urls")),
    path("api/v1/tenants/", include("apps.tenants.urls")),
]

if not (settings.PRODUCTION or settings.TESTING):
    urlpatterns += [
        path("login", development_spa),
        re_path(r"^backoffice(?:/.*)?$", development_spa),
        path("businesses", development_spa),
        path("businesses/<uuid:tenant_id>/services", development_spa),
    ]
