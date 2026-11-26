from django.db.models import Q
from django.db.models.functions import Coalesce, Lower

from .models import City, Country, Region, UserLocationPreference


def name_search(queryset, search):
    if not search:
        return queryset
    return queryset.filter(
        Q(name__icontains=search) | Q(name_en__icontains=search) | Q(name_fa__icontains=search)
    )


def active_countries(search=""):
    return name_search(Country.objects.filter(is_active=True), search).order_by(
        Lower("name"), "code"
    )


def active_regions(country=None, search=""):
    regions = Region.objects.filter(is_active=True, country__is_active=True).select_related(
        "country"
    )
    if country is not None:
        regions = regions.filter(country_id=country)
    return name_search(regions, search).order_by(Lower("name"), "id")


def active_cities():
    return (
        City.objects.filter(is_active=True)
        .filter(
            Q(region__is_active=True, region__country__is_active=True)
            | Q(fallback_country__is_active=True)
        )
        .select_related("region__country", "fallback_country")
    )


def search_cities(*, country=None, region_id=None, search=""):
    cities = active_cities()
    if region_id is not None:
        cities = cities.filter(region_id=region_id, region__country_id=country)
    elif country is not None:
        cities = cities.filter(Q(region__country_id=country) | Q(fallback_country_id=country))
    return name_search(cities, search).order_by(
        Lower("name"), Coalesce("region__country_id", "fallback_country_id"), "region_id", "id"
    )


def user_preference(user):
    return (
        UserLocationPreference.objects.filter(user=user)
        .select_related("city__region__country", "city__fallback_country")
        .first()
    )
