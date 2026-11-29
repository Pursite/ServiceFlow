from django.contrib import admin

from .models import City, Country, Region


class GeographicAdmin(admin.ModelAdmin):
    stable_fields = ()

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        source_fields = ("name", "name_en", "name_fa") if obj.source_managed else ()
        if obj.source_managed and isinstance(obj, City):
            source_fields += ("timezone",)
        return self.stable_fields + source_fields


@admin.register(Country)
class CountryAdmin(GeographicAdmin):
    stable_fields = ("code",)
    list_display = ("code", "name", "is_active")
    list_filter = ("is_active",)
    ordering = ("name", "code")
    search_fields = ("code", "name")


@admin.register(Region)
class RegionAdmin(GeographicAdmin):
    stable_fields = ("country", "subdivision_suffix")
    list_display = ("name", "code", "country", "is_active")
    list_filter = ("country", "is_active")
    list_select_related = ("country",)
    ordering = ("name", "id")
    search_fields = ("name", "country__code", "subdivision_suffix")


@admin.register(City)
class CityAdmin(GeographicAdmin):
    stable_fields = ("id", "region", "fallback_country")
    list_display = ("name", "region", "timezone", "is_active")
    list_filter = ("region__country", "fallback_country", "is_active")
    list_select_related = ("region",)
    ordering = ("name", "id")
    search_fields = ("name", "region__name", "region__country__code")
