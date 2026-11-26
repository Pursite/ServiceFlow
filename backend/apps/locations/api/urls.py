from django.urls import path

from .views import CityDetail, CityList, CountryList, PreferenceView, RegionList

app_name = "locations_api"

urlpatterns = [
    path("countries/", CountryList.as_view(), name="countries"),
    path("regions/", RegionList.as_view(), name="regions"),
    path("cities/", CityList.as_view(), name="cities"),
    path("cities/<str:id>/", CityDetail.as_view(), name="city-detail"),
    path("me/", PreferenceView.as_view(), name="me"),
]
