# encoding: utf-8

"""
Models for application geomatics

authors: guillaume.libersat@beta.gouv.fr, raphael.marvie@beta.gouv.fr
created: 2021-07-12 12:05:28 CEST
"""

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver


class CountryOnSiteManager(models.Manager):
    """Country of the current site"""

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(configurations__site_configurations__site=settings.SITE_ID)
        )


class Country(models.Model):
    """Represents a Country (ISO 3166-1 alpha-2 code)"""

    objects = models.Manager()
    on_site = CountryOnSiteManager()

    code = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=64)

    class Meta:
        verbose_name = "pays"
        verbose_name_plural = "pays"

    def __str__(self):  # pragma: nocover
        return self.name


class GeographicConfiguration(models.Model):
    """Local conventions (labels, locale, map, geocoder) of a country"""

    BAN = "ban"
    ICAR = "icar"
    GEOCODER_CHOICES = [(BAN, "BAN"), (ICAR, "ICAR")]
    GEOCODER_URLS = {
        BAN: "https://api-adresse.data.gouv.fr/search/",
        ICAR: "https://geoservices.wallonie.be/geocodeWS/geocode",
    }
    CACHE_TIMEOUT = 5 * 60

    code = models.CharField("code", max_length=8, primary_key=True)
    name = models.CharField("nom", max_length=64)
    country = models.ForeignKey(
        "Country",
        on_delete=models.PROTECT,
        related_name="configurations",
        verbose_name="pays",
    )
    locale = models.CharField(
        "langue",
        max_length=5,
        validators=[RegexValidator(r"^[a-z]{2}_[A-Z]{2}$", "Format attendu : xx_XX")],
    )
    admin_unit_0_label = models.CharField("libellé du niveau 0", max_length=64)
    admin_unit_1_label = models.CharField("libellé du niveau 1", max_length=64)
    admin_unit_1_all_label = models.CharField(
        "libellé du niveau 1 : tous", max_length=64
    )
    admin_unit_1_mine_label = models.CharField(
        "libellé du niveau 1 : les miens", max_length=64
    )
    admin_unit_1_none_label = models.CharField(
        "libellé du niveau 1 : aucun", max_length=64
    )
    commune_label = models.CharField("libellé de la commune", max_length=64)
    commune_code_label = models.CharField("libellé du code commune", max_length=64)
    postcode_label = models.CharField("libellé du code postal", max_length=64)
    postcode_length = models.PositiveSmallIntegerField(
        "longueur du code postal",
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    geocoder = models.CharField("géocodeur", max_length=8, choices=GEOCODER_CHOICES)
    map_latitude = models.FloatField(
        "latitude du centre de la carte",
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    map_longitude = models.FloatField(
        "longitude du centre de la carte",
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )

    class Meta:
        verbose_name = "configuration géographique"
        verbose_name_plural = "configurations géographiques"

    def __str__(self):  # pragma: nocover
        return self.name

    @staticmethod
    def cache_key(code):
        return f"geographic-configuration:{code}"

    def as_dict(self):
        return {
            "code": self.code,
            "name": self.name,
            "locale": self.locale,
            "country": {"code": self.country_id, "name": self.country.name},
            "admin_unit_0": {"label": self.admin_unit_0_label},
            "admin_unit_1": {
                "label": self.admin_unit_1_label,
                "all_label": self.admin_unit_1_all_label,
                "mine_label": self.admin_unit_1_mine_label,
                "none_label": self.admin_unit_1_none_label,
            },
            "commune": {
                "label": self.commune_label,
                "code_label": self.commune_code_label,
            },
            "postcode": {
                "label": self.postcode_label,
                "length": self.postcode_length,
            },
            "map": {
                "geocoder": self.geocoder,
                "geocoding_url": self.GEOCODER_URLS[self.geocoder],
                "service_url": settings.LEAFLET_CONFIG["TILES"][0][1],
                "center": {"lat": self.map_latitude, "long": self.map_longitude},
            },
        }

    @classmethod
    def get_cached(cls, code):
        key = cls.cache_key(code)
        data = cache.get(key)
        if data is None:
            data = cls.objects.select_related("country").get(code=code).as_dict()
            cache.set(key, data, cls.CACHE_TIMEOUT)
        return data


def _forget(codes):
    keys = [GeographicConfiguration.cache_key(code) for code in codes]
    transaction.on_commit(lambda: cache.delete_many(keys))


@receiver([post_save, post_delete], sender=GeographicConfiguration)
def forget_configuration(sender, instance, **kwargs):
    _forget([instance.code])


@receiver(post_save, sender=Country)
def forget_country_configurations(sender, instance, **kwargs):
    _forget(instance.configurations.values_list("code", flat=True))


class AdministrativeUnit0OnSiteManager(models.Manager):
    """Units of the current site's country"""

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(country__in=Country.on_site.all())
            .order_by("name")
        )


class AdministrativeUnit0(models.Model):
    """Represents a level-0 administrative unit (e.g. a region)"""

    objects = models.Manager()
    on_site = AdministrativeUnit0OnSiteManager()

    country = models.ForeignKey(
        "Country",
        on_delete=models.PROTECT,
        related_name="admin_units_0",
    )

    code = models.CharField(max_length=2)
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


class AdministrativeUnit1OnSiteManager(models.Manager):
    """Units of the current site's country"""

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(admin_unit_0__in=AdministrativeUnit0.on_site.all())
            .order_by("name")
        )


class AdministrativeUnit1(models.Model):
    """Represents a level-1 administrative unit (e.g. a department)"""

    objects = AdministrativeUnit1Manager()
    on_site = AdministrativeUnit1OnSiteManager()

    admin_unit_0 = models.ForeignKey(
        "AdministrativeUnit0", on_delete=models.CASCADE, related_name="admin_units_1"
    )

    code = models.CharField(max_length=3)
    name = models.CharField(max_length=64)

    class Meta:
        verbose_name = "unité administrative de niveau 1"
        verbose_name_plural = "unités administratives de niveau 1"
        unique_together = [["admin_unit_0", "code"]]

    def __str__(self):  # pragma: nocover
        return self.name

    def clean(self):
        super().clean()
        if self.admin_unit_0_id is None:
            return
        same_code = AdministrativeUnit1.objects.filter(
            admin_unit_0__country_id=self.admin_unit_0.country_id, code=self.code
        )
        if same_code.exclude(pk=self.pk).exists():
            raise ValidationError({"code": "Ce code est déjà utilisé dans ce pays."})


class CommuneOnSiteManager(models.Manager):
    """Communes of the current site's country"""

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(admin_unit_1__in=AdministrativeUnit1.on_site.all())
        )


class Commune(models.Model):
    """Represents a Commune"""

    objects = models.Manager()
    on_site = CommuneOnSiteManager()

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
            return cls.on_site.filter(postal=code)[0]
        except IndexError:
            return

    @classmethod
    def get_by_insee_code(cls, code):
        """Return commune matching the given insee code or None"""
        try:
            return cls.on_site.filter(insee=code).first()
        except IndexError:
            return

    @property
    def postal_and_insee_codes(self) -> list[str]:
        return [self.postal, self.insee]


# eof
