from django.contrib import admin

from .models import City, Country, Region


class GeographicAdmin(admin.ModelAdmin):
    stable_fields = ()

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return self.stable_fields if obj is not None else ()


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
    stable_fields = ("id", "region")
    list_display = ("name", "region", "timezone", "is_active")
    list_filter = ("region__country", "is_active")
    list_select_related = ("region",)
    ordering = ("name", "id")
    search_fields = ("name", "region__name", "region__country__code")
