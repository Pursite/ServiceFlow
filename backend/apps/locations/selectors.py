from unicodedata import normalize

from .models import City, Country, Region, UserLocationPreference

IRAN = "IR"
IRAN_TIMEZONE = "Asia/Tehran"
PERSIAN_FOLD = str.maketrans("يىك", "ییک")
PERSIAN_ORDER = {letter: index for index, letter in enumerate("اآبپتثجچحخدذرزژسشصضطظعغفقکگلمنوهی")}


def normalized_search(value):
    return "".join(
        normalize("NFC", value).translate(PERSIAN_FOLD).casefold().replace("\u200c", "").split()
    )


def ordered_places(rows, language=None, search=""):
    query = normalized_search(search)
    results = []
    for row in rows:
        names = [row.name, row.name_fa or "", row.name_en or ""]
        if query and not any(query in normalized_search(name) for name in names):
            continue
        localized = (
            row.name_fa if language == "fa" else row.name_en if language == "en" else None
        ) or row.name
        key = normalized_search(localized)
        if language == "fa":
            key = tuple(
                PERSIAN_ORDER.get(letter, len(PERSIAN_ORDER) + ord(letter)) for letter in key
            )
        results.append((key, str(row.pk), row))
    return [row for _, _, row in sorted(results)]


def active_countries(search="", language=None):
    return ordered_places(Country.objects.filter(pk=IRAN, is_active=True), language, search)


def active_regions(country=IRAN, search="", language=None):
    regions = Region.objects.filter(
        is_active=True,
        iran_source_id__isnull=False,
        country_id=country,
        country__code=IRAN,
        country__is_active=True,
    ).select_related("country")
    return ordered_places(regions, language, search)


def active_cities():
    return City.objects.filter(
        is_active=True,
        iran_source_id__isnull=False,
        region__is_active=True,
        region__iran_source_id__isnull=False,
        region__country_id=IRAN,
        region__country__is_active=True,
    ).select_related("region__country")


def search_cities(*, country=IRAN, region_id=None, search="", language=None):
    cities = active_cities().filter(region__country_id=country)
    if region_id is not None:
        cities = cities.filter(region_id=region_id)
    return ordered_places(cities, language, search)


def user_preference(user):
    return (
        UserLocationPreference.objects.filter(user=user)
        .select_related("city__region__country", "city__fallback_country")
        .first()
    )
