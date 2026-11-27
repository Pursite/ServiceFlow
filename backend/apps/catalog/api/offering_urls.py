from django.urls import path

from . import offerings as api

app_name = "tenant_catalog"
urlpatterns = [
    path("currency/", api.CurrencyView.as_view(), name="currency"),
    path("me/templates/", api.TemplateBrowse.as_view(), name="templates"),
    path("me/offerings/", api.MyOfferings.as_view(), name="my_offerings"),
    path("me/offerings/from-template/", api.FromTemplate.as_view(), name="from_template"),
    path("me/offerings/custom/", api.CustomOffering.as_view(), name="custom"),
    path("me/offerings/<uuid:offering_id>/", api.MyOffering.as_view(), name="my_offering"),
    path(
        "me/offerings/<uuid:offering_id>/activation/", api.Activation.as_view(), name="activation"
    ),
    path("providers/offerings/", api.ProviderOfferings.as_view(), name="provider_offerings"),
    path(
        "providers/<uuid:provider_id>/offerings/<uuid:offering_id>/commercial-terms/",
        api.OwnerOverride.as_view(),
        name="owner_override",
    ),
]

public_patterns = [
    path(
        "public/<uuid:tenant_id>/providers/", api.PublicProviders.as_view(), name="public_providers"
    ),
    path(
        "public/<uuid:tenant_id>/providers/<uuid:provider_id>/services/",
        api.PublicServices.as_view(),
        name="public_provider_services",
    ),
]
