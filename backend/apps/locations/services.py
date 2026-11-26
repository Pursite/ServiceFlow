from django.db import transaction

from apps.accounts.services.authentication import lock_actor

from .models import City, Country, Region, UserLocationPreference
from .selectors import active_cities


class InvalidSelection(ValueError):
    def __init__(self, field, code):
        super().__init__(code)
        self.field = field
        self.code = code


@transaction.atomic
def set_preference(actor, *, city_id, country=None):
    user = lock_actor(actor)
    candidate = active_cities().filter(pk=city_id).first()
    if candidate is None:
        raise InvalidSelection("city_id", "invalid_location")
    country_id = candidate.country.pk
    if country is not None and country != country_id:
        raise InvalidSelection("country", "country_mismatch")
    # Publication and selection both lock the country before its children.
    locked_country = (
        Country.objects.select_for_update(no_key=True).filter(pk=country_id, is_active=True).first()
    )
    if locked_country is None:
        raise InvalidSelection("city_id", "invalid_location")
    region = None
    if candidate.region_id is not None:
        region = (
            Region.objects.select_for_update(no_key=True)
            .filter(pk=candidate.region_id, country_id=country_id, is_active=True)
            .first()
        )
        if region is None:
            raise InvalidSelection("city_id", "invalid_location")
        region.country = locked_country
    city = (
        City.objects.select_for_update(no_key=True)
        .filter(
            pk=city_id,
            is_active=True,
            region_id=candidate.region_id,
            fallback_country_id=candidate.fallback_country_id,
        )
        .first()
    )
    if city is None:
        raise InvalidSelection("city_id", "invalid_location")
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
