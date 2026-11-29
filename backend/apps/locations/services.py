from django.db import transaction

from apps.accounts.services.authentication import lock_actor

from .models import City, Country, Region, UserLocationPreference
from .selectors import IRAN, active_cities


class InvalidSelection(ValueError):
    def __init__(self, field, code):
        super().__init__(code)
        self.field = field
        self.code = code


def lock_city_hierarchy(*, city_id, country_id, region_id, active=True):
    if country_id != IRAN or region_id is None:
        raise InvalidSelection("city_id", "invalid_location")
    enabled = {"is_active": True} if active else {}
    # Publication and selection both lock the country before its children.
    locked_country = (
        Country.objects.select_for_update(no_key=True).filter(pk=country_id, **enabled).first()
    )
    if locked_country is None:
        raise InvalidSelection("city_id", "invalid_location")
    region = None
    if region_id is not None:
        region = (
            Region.objects.select_for_update(no_key=True)
            .filter(pk=region_id, country_id=country_id, iran_source_id__isnull=False, **enabled)
            .first()
        )
        if region is None:
            raise InvalidSelection("city_id", "invalid_location")
        region.country = locked_country
    city = (
        City.objects.select_for_update(no_key=True)
        .filter(
            pk=city_id,
            iran_source_id__isnull=False,
            **enabled,
            region_id=region_id,
            fallback_country_id=country_id if region_id is None else None,
        )
        .first()
    )
    if city is None:
        raise InvalidSelection("city_id", "invalid_location")
    return locked_country, region, city


@transaction.atomic
def set_preference(actor, *, city_id, country=None, region_id=None):
    user = lock_actor(actor)
    candidate = active_cities().filter(pk=city_id).first()
    if candidate is None:
        raise InvalidSelection("city_id", "invalid_location")
    if region_id is not None and region_id != candidate.region_id:
        raise InvalidSelection("region_id", "region_country_mismatch")
    country_id = candidate.country.pk
    if country is not None and country != country_id:
        raise InvalidSelection("country", "country_mismatch")
    locked_country, region, city = lock_city_hierarchy(
        city_id=city_id,
        country_id=country_id,
        region_id=candidate.region_id,
    )
    preference, _ = UserLocationPreference.objects.get_or_create(user=user, defaults={"city": city})
    changed = preference.city_id != city.id
    if region is not None:
        city.region = region
    else:
        city.fallback_country = locked_country
    preference.city = city
    if changed:
        preference.save(update_fields=("city", "updated_at"))
    return preference


@transaction.atomic
def clear_preference(actor):
    user = lock_actor(actor)
    UserLocationPreference.objects.filter(user=user).delete()
