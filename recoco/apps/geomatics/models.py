# encoding: utf-8

"""
Models for application geomatics

authors: guillaume.libersat@beta.gouv.fr, raphael.marvie@beta.gouv.fr
created: 2021-07-12 12:05:28 CEST
"""

from django.conf import settings
from django.db import models


class Country(models.Model):
    """Represents a Country (ISO 3166-1 alpha-2 code)"""

    code = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=64)

    class Meta:
        verbose_name = "pays"
        verbose_name_plural = "pays"

    def __str__(self):  # pragma: nocover
        return self.name


class CountryOnSiteManager(models.Manager):
    """Units of the current site's country"""

    def __init__(self, country_field):
        super().__init__()
        self.country_field = country_field

    def get_queryset(self):
        lookup = f"{self.country_field}__site_configurations__site_id"
        return (
            super().get_queryset().filter(**{lookup: settings.SITE_ID}).order_by("name")
        )


class AdministrativeUnit0(models.Model):
    """Represents a level-0 administrative unit (e.g. a region)"""

    objects = models.Manager()
    on_site = CountryOnSiteManager("country")

    country = models.ForeignKey(
        "Country",
        on_delete=models.PROTECT,
        related_name="admin_units_0",
    )

    code = models.CharField(max_length=5)
    name = models.CharField(max_length=64)

    class Meta:
        verbose_name = "unité administrative de niveau 0"
        verbose_name_plural = "unités administratives de niveau 0"
        unique_together = [["country", "code"]]

    def __str__(self):  # pragma: nocover
        return self.name


class AdministrativeUnit1Manager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().order_by("name")


class AdministrativeUnit1(models.Model):
    """Represents a level-1 administrative unit (e.g. a department)"""

    objects = AdministrativeUnit1Manager()
    on_site = CountryOnSiteManager("admin_unit_0__country")

    admin_unit_0 = models.ForeignKey(
        "AdministrativeUnit0", on_delete=models.CASCADE, related_name="admin_units_1"
    )

    code = models.CharField(max_length=5)
    name = models.CharField(max_length=64)

    class Meta:
        verbose_name = "unité administrative de niveau 1"
        verbose_name_plural = "unités administratives de niveau 1"
        unique_together = [["admin_unit_0", "code"]]

    def __str__(self):  # pragma: nocover
        return self.name


class Commune(models.Model):
    """Represents a Commune"""

    admin_unit_1 = models.ForeignKey("AdministrativeUnit1", on_delete=models.CASCADE)

    insee = models.CharField(max_length=5)
    postal = models.CharField(max_length=5)
    name = models.CharField(max_length=64)

    longitude = models.FloatField(default=0.0)
    latitude = models.FloatField(default=0.0)

    class Meta:
        verbose_name = "commune"
        verbose_name_plural = "communes"
        unique_together = [["insee", "postal"]]

    def __str__(self):  # pragma: nocover
        return self.name

    @classmethod
    def get_by_postal_code(cls, code):
        """Return first commune matching given postal code or None"""
        try:
            return cls.objects.filter(postal=code)[0]
        except IndexError:
            return

    @classmethod
    def get_by_insee_code(cls, code):
        """Return commune matching the given insee code or None"""
        try:
            return cls.objects.filter(insee=code).first()
        except IndexError:
            return

    @property
    def postal_and_insee_codes(self) -> list[str]:
        return [self.postal, self.insee]


# eof
