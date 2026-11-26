from django.db import transaction

from apps.accounts.services.authentication import lock_actor

from .models import UserLocationPreference
from .selectors import active_cities


class InvalidSelection(ValueError):
    def __init__(self, field, code):
        super().__init__(code)
        self.field = field
        self.code = code


@transaction.atomic
def set_preference(actor, *, city_id, country=None):
    user = lock_actor(actor)
    # Hold the availability decision through commit, including parent deactivation.
    city = (
        active_cities()
        .select_for_update(of=("self", "region", "region__country"), no_key=True)
        .filter(pk=city_id)
        .first()
    )
    if city is None:
        raise InvalidSelection("city_id", "invalid_location")
    if country is not None and city.region.country_id != country:
        raise InvalidSelection("country", "country_mismatch")
    preference, created = UserLocationPreference.objects.get_or_create(
        user=user, defaults={"city": city}
    )
    if not created and preference.city_id != city.id:
        preference.city = city
        preference.save(update_fields=("city", "updated_at"))
    # Reuse the catalog rows already checked for this request, including on an identical PUT.
    preference.city = city
    return preference


@transaction.atomic
def clear_preference(actor):
    user = lock_actor(actor)
    UserLocationPreference.objects.filter(user=user).delete()
