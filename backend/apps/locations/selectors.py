from django.db.models.functions import Lower

from .models import City, Country, Region, UserLocationPreference


def active_countries():
    return Country.objects.filter(is_active=True).order_by(Lower("name"), "code")


def active_regions(country):
    return (
        Region.objects.filter(is_active=True, country__is_active=True, country_id=country)
        .select_related("country")
        .order_by(Lower("name"), "id")
    )


def active_cities():
    return City.objects.filter(
        is_active=True, region__is_active=True, region__country__is_active=True
    ).select_related("region__country")


def search_cities(*, country=None, search=""):
    cities = active_cities()
    if country is not None:
        cities = cities.filter(region__country_id=country)
    if search:
        cities = cities.filter(name__icontains=search)
    return cities.order_by(Lower("name"), "region__country_id", "region_id", "id")


def user_preference(user):
    return (
        UserLocationPreference.objects.filter(user=user)
        .select_related("city__region__country")
        .first()
    )
