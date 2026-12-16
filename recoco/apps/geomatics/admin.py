from django.contrib import admin

from . import models


@admin.register(models.Country)
class CountryAdmin(admin.ModelAdmin):
    pass


@admin.register(models.AdministrativeUnit0)
class AdministrativeUnit0Admin(admin.ModelAdmin):
    list_display = ["name", "code", "country"]
    list_filter = ["country"]


@admin.register(models.AdministrativeUnit1)
class AdministrativeUnit1Admin(admin.ModelAdmin):
    pass


@admin.register(models.Commune)
class CommuneAdmin(admin.ModelAdmin):
    search_fields = ["name", "postal", "insee"]
    list_display = ["name", "postal", "insee"]


@admin.register(models.GeographicConfiguration)
class GeographicConfigurationAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "country", "locale"]
    list_filter = ["country"]

    def get_readonly_fields(self, request, obj=None):
        return ["code"] if obj else []
