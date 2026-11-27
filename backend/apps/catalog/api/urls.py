from django.urls import path

from .views import BusinessCategoryList, ProfessionList, ServiceTemplateList

app_name = "catalog_api"

urlpatterns = [
    path("business-categories/", BusinessCategoryList.as_view(), name="business-categories"),
    path("professions/", ProfessionList.as_view(), name="professions"),
    path("service-templates/", ServiceTemplateList.as_view(), name="service-templates"),
]
