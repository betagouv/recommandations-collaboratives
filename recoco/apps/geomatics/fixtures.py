from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.sites.models import Site
from model_bakery import baker

from recoco.apps.geomatics.models import (
    AdministrativeUnit0,
    AdministrativeUnit1,
    Commune,
    Country,
    GeographicConfiguration,
)
from recoco.apps.home.models import SiteConfiguration

# transactional tests flush the rows seeded by the migrations: seed them again
seed_geographic_configurations = import_module(
    "recoco.apps.geomatics.migrations.0012_seed_geographic_configurations"
).seed_geographic_configurations


@pytest.fixture(scope="session", autouse=True)
def setup_geographic_db(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        # a reused database may have been flushed by transactional tests
        seed_geographic_configurations(apps, None)


@pytest.fixture
def site_country(current_site):
    seed_geographic_configurations(apps, None)
    if not SiteConfiguration.objects.filter(site=current_site).exists():
        baker.make(
            SiteConfiguration, site=current_site, geographic_configuration_id="FR"
        )
    return Country.objects.get(code="FR")


@pytest.fixture
def be_site(db):
    seed_geographic_configurations(apps, None)
    site = baker.make(Site)
    baker.make(SiteConfiguration, site=site, geographic_configuration_id="WA")
    return site


@pytest.fixture
def units_01(site_country, be_site):
    """A French and a Belgian department sharing the code "01"."""
    fr_region = baker.make(
        AdministrativeUnit0,
        code="84",
        name="Auvergne-Rhône-Alpes",
        country=site_country,
    )
    be_region = baker.make(
        AdministrativeUnit0,
        code="WA",
        name="Région wallonne",
        country=Country.objects.get(code="BE"),
    )
    fr = baker.make(AdministrativeUnit1, code="01", name="Ain", admin_unit_0=fr_region)
    be = baker.make(
        AdministrativeUnit1,
        code="01",
        name="Brabant wallon",
        admin_unit_0=be_region,
    )
    return fr, be


@pytest.fixture
def dept_39(site_country):
    region = baker.make(
        AdministrativeUnit0,
        code="84",
        name="Bourgogne-Franche-Comté",
        country=site_country,
    )
    return baker.make(AdministrativeUnit1, code="39", name="Jura", admin_unit_0=region)


@pytest.fixture
def communes_01(units_01, be_site):
    fr, be = units_01
    return (
        baker.make(Commune, admin_unit_1=fr, insee="01001", postal="01400"),
        baker.make(Commune, admin_unit_1=be, insee="01001", postal="01401"),
    )


@pytest.fixture
def wallonia(be_site):
    return GeographicConfiguration.objects.get(code="WA")


@pytest.fixture
def department_with_id_1(db):
    return baker.make(AdministrativeUnit1, id=1, code="99")


@pytest.fixture
def department_01(db):
    france = Country.objects.get(code="FR")
    return baker.make(
        AdministrativeUnit1, id=2, code="01", admin_unit_0__country=france
    )
