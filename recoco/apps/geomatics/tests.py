# encoding: utf-8

"""
Testing geomatics application

authors: guillaume.libersat@beta.gouv.fr, raphael.marvie@beta.gouv.fr
created: 2021-10-11 19:06:54 CEST
"""

import io
from unittest.mock import mock_open, patch

import pytest
from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.auth import models as auth_models
from django.contrib.sites.models import Site
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.urls import reverse
from model_bakery import baker

from recoco.apps.addressbook import models as addressbook_models
from recoco.apps.geomatics.management.commands.loadcommunes import (
    get_department,
    get_france,
    get_region,
)
from recoco.apps.geomatics.management.commands.mergecommunes import merge_communes
from recoco.apps.home.models import SiteConfiguration
from recoco.apps.projects import models as project_models

from . import models
from .fixtures import seed_geographic_configurations
from .forms import (
    AdministrativeUnit1CodesField,
    AdministrativeUnits1FormMixin,
    keep_other_countries,
)


@pytest.fixture(autouse=True)
def clear_lru_caches():
    get_france.cache_clear()
    get_region.cache_clear()
    get_department.cache_clear()


##### Country ######
@pytest.mark.django_db
def test_country_str_returns_name():
    country = baker.make(models.Country, code="BE", name="Belgique")
    assert str(country) == "Belgique"


@pytest.mark.django_db
def test_region_requires_a_country():
    """Phase 2 tightens country to non-null now that every region is backfilled."""
    with pytest.raises(IntegrityError):
        baker.make(
            models.AdministrativeUnit0,
            code="84",
            name="Auvergne-Rhône-Alpes",
            country=None,
        )


@pytest.mark.django_db
def test_region_can_be_scoped_to_a_country():
    belgium = baker.make(models.Country, code="BE", name="Belgique")
    region = baker.make(
        models.AdministrativeUnit0, code="WA", name="Région wallonne", country=belgium
    )
    assert region.country == belgium
    assert region in belgium.admin_units_0.all()


@pytest.mark.django_db
def test_two_regions_can_share_a_code_across_countries():
    """`code` is only unique per-country now (region/department use surrogate ids)."""
    france = baker.make(models.Country, code="FR", name="France")
    belgium = baker.make(models.Country, code="BE", name="Belgique")
    baker.make(
        models.AdministrativeUnit0,
        code="84",
        name="Auvergne-Rhône-Alpes",
        country=france,
    )
    same_code_other_country = baker.make(
        models.AdministrativeUnit0,
        code="84",
        name="Some Belgian region",
        country=belgium,
    )
    assert same_code_other_country.pk is not None


@pytest.mark.django_db
def test_two_departments_can_share_a_code_across_regions():
    region_a = baker.make(
        models.AdministrativeUnit0, code="84", name="Auvergne-Rhône-Alpes"
    )
    region_b = baker.make(models.AdministrativeUnit0, code="11", name="Île-de-France")
    baker.make(models.AdministrativeUnit1, code="01", name="Ain", admin_unit_0=region_a)
    same_code_other_region = baker.make(
        models.AdministrativeUnit1,
        code="01",
        name="Some other department",
        admin_unit_0=region_b,
    )
    assert same_code_other_region.pk is not None


@pytest.mark.django_db
def test_seed_france_country_migration_seeds_france():
    """The 0007 data migration seeds a France Country row."""
    france = models.Country.objects.get(code="FR")
    assert france.name == "France"


##### Loading ######
def test_load_communes_fails_when_no_file_provided():
    with pytest.raises(CommandError):
        call_command("loadcommunes")


@pytest.mark.django_db
def test_load_empty_file_do_not_create_anything():
    with patch("builtins.open", mock_open(read_data="")):
        call_command("loadcommunes", "empty.csv")
    assert models.AdministrativeUnit0.objects.count() == 0
    assert models.AdministrativeUnit1.objects.count() == 0
    assert models.Commune.objects.count() == 0


@pytest.mark.django_db
def test_load_file_create_region_department_and_commune():
    with patch("builtins.open", mock_open(read_data=CSV)):
        call_command("loadcommunes", "communes.csv")
    region = models.AdministrativeUnit0.objects.all()[0]
    assert region.name == "Auvergne-Rhône-Alpes"
    assert region.code == "84"
    assert region.country.code == "FR"
    department = models.AdministrativeUnit1.objects.all()[0]
    assert department.name == "Ain"
    assert department.code == "01"
    commune = models.Commune.objects.all()[0]
    assert commune.name == "L'Abergement-Clémenciat"
    assert commune.insee == "01001"
    assert commune.postal == "01400"
    assert commune.latitude == 46.153
    assert commune.longitude == 4.926


@pytest.mark.django_db
def test_load_file_existing_commune_not_duplicated():
    with patch("builtins.open", mock_open(read_data=CSV)):
        call_command("loadcommunes", "communes.csv")
        call_command("loadcommunes", "communes.csv")
    assert models.Commune.objects.count() == 1


####### Commune merging ########

CSV = """,code_insee,nom_standard,code_postal,dep_code,dep_nom,reg_code,reg_nom,latitude_centre,longitude_centre
0,01001,L'Abergement-Clémenciat,01400,01,Ain,84,Auvergne-Rhône-Alpes,46.153,4.926
"""

MERGE_CSV_HEADER = (
    "Date,Code INSEE Commune Nouvelle,Nom Commune Nouvelle Siège,"
    "Code INSEE Commune Déléguée (non actif),Nom Commune Déléguée,"
    "Adresse 2016 - L6 Code Postal\n"
)


def make_merge_csv(*rows):
    """Build a merge CSV string from (old_insee, new_insee, new_postal) tuples."""
    lines = MERGE_CSV_HEADER
    for old, new, postal in rows:
        lines += f"AVRIL 2016,{new},Commune Nouvelle,{old},Commune Déléguée,{postal}\n"
    return lines


# --- Pass 1: create / rename new communes ---


@pytest.mark.django_db
def test_merge_pass1_creates_new_commune(dept_39):
    baker.make(models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39)
    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )
    assert created == 1
    assert models.Commune.objects.filter(insee="39378", postal="39320").exists()


@pytest.mark.django_db
def test_merge_pass1_renames_existing_commune_when_name_differs(dept_39):
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="Ancien Nom",
        admin_unit_1=dept_39,
    )
    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )
    assert renamed == 1
    assert (
        models.Commune.objects.get(insee="39378", postal="39320").name
        == "Commune Nouvelle"
    )


@pytest.mark.django_db
def test_merge_pass1_falls_back_to_old_commune_postal(dept_39):
    baker.make(models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39)
    csv_data = make_merge_csv(("39023", "39378", ""))  # no postal in CSV
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )
    assert created == 1
    assert models.Commune.objects.filter(insee="39378", postal="39190").exists()


@pytest.mark.django_db
def test_merge_pass1_warns_when_no_postal_and_no_old_commune():
    stdout = io.StringIO()
    # No old commune in DB and no postal in CSV
    csv_data = make_merge_csv(("39023", "39378", ""))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, stdout
        )
    assert created == 0
    assert warned == 1
    assert "WARNING" in stdout.getvalue()


# --- Pass 2: update project references ---


@pytest.mark.django_db
def test_merge_pass2_updates_project_commune(dept_39):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39
    )
    new_commune = baker.make(
        models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39
    )
    project = baker.make(project_models.Project, commune=old_commune)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )

    project.refresh_from_db()
    assert project.commune == new_commune
    assert updated == 1
    assert warned == 0


@pytest.mark.django_db
def test_merge_pass2_skips_when_no_projects(dept_39):
    baker.make(models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39)
    baker.make(models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )
    assert updated == 0


# --- Pass 3: delete orphan old communes ---


@pytest.mark.django_db
def test_merge_pass3_deletes_orphan_old_commune(dept_39):
    baker.make(models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39)
    baker.make(models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )
    assert deleted == 1
    assert not models.Commune.objects.filter(insee="39023").exists()


@pytest.mark.django_db
def test_merge_pass2_keeps_projects_of_other_countries(dept_39):
    baker.make(models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39)
    belgian_commune = baker.make(
        models.Commune, insee="39023", admin_unit_1__admin_unit_0__country__code="BE"
    )
    project = baker.make(project_models.Project, commune=belgian_commune)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        merge_communes("merge.csv", False, io.StringIO())

    project.refresh_from_db()
    assert project.commune == belgian_commune


@pytest.mark.django_db
def test_merge_pass3_keeps_communes_of_other_countries(dept_39):
    belgian_commune = baker.make(
        models.Commune, insee="39023", admin_unit_1__admin_unit_0__country__code="BE"
    )

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        merge_communes("merge.csv", False, io.StringIO())

    assert models.Commune.objects.filter(pk=belgian_commune.pk).exists()


@pytest.mark.django_db
def test_merge_pass3_keeps_commune_still_used_by_project(dept_39):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39
    )
    baker.make(models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39)
    baker.make(project_models.Project, commune=old_commune)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        merge_communes("merge.csv", False, io.StringIO())

    # After pass 2 the project points to new commune; old commune is now orphan and deleted
    assert not models.Commune.objects.filter(insee="39023").exists()


@pytest.mark.django_db
def test_merge_pass3_does_not_delete_self_merging_commune(dept_39):
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="Commune Nouvelle",
        admin_unit_1=dept_39,
    )
    csv_data = make_merge_csv(("39378", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", False, io.StringIO()
        )
    assert deleted == 0
    assert models.Commune.objects.filter(insee="39378").exists()


# --- Dry run ---


@pytest.mark.django_db
def test_merge_dry_run_does_not_write(dept_39):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39
    )
    baker.make(models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39)
    project = baker.make(project_models.Project, commune=old_commune)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        created, renamed, updated, deleted, warned = merge_communes(
            "merge.csv", True, io.StringIO()
        )

    project.refresh_from_db()
    assert project.commune == old_commune
    assert updated == 1
    assert deleted == 0
    assert models.Commune.objects.filter(insee="39023").exists()  # not deleted


# --- Management command ---


@pytest.mark.django_db
def test_mergecommunes_command_updates_project_and_prints_summary(capsys, dept_39):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", admin_unit_1=dept_39
    )
    new_commune = baker.make(
        models.Commune, insee="39378", postal="39320", admin_unit_1=dept_39
    )
    project = baker.make(project_models.Project, commune=old_commune)

    csv_data = make_merge_csv(("39023", "39378", "39320"))
    with patch("builtins.open", mock_open(read_data=csv_data)):
        call_command("mergecommunes", "merge.csv")

    project.refresh_from_db()
    assert project.commune == new_commune

    captured = capsys.readouterr()
    assert "Projects updated:  1" in captured.out
    assert "Communes deleted:  1" in captured.out
    assert "Warnings:          0" in captured.out


# --- Rest routes ---


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name", ["admin-units-0-list", "admin-units-1-list", "communes-list"]
)
def test_anonymous_user_can_access_geomatics_rest_endpoint(api_client, url_name):
    response = api_client.get(reverse(url_name))
    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name", ["admin-units-0-list", "admin-units-1-list", "communes-list"]
)
def test_logged_in_user_can_access_geomatics_rest_endpoint(api_client, url_name):
    user = baker.make(auth_models.User)
    api_client.force_authenticate(user=user)

    response = api_client.get(reverse(url_name))
    assert response.status_code == 200


##### Country on site ######


class AdministrativeUnitsForm(AdministrativeUnits1FormMixin, forms.Form):
    admin_units_1 = AdministrativeUnit1CodesField(required=False)


@pytest.mark.django_db
def test_on_site_units_follow_the_current_site(units_01, be_site):
    fr, be = units_01
    assert list(models.AdministrativeUnit1.on_site.filter(code="01")) == [fr]
    with settings.SITE_ID.override(be_site.pk):
        assert list(models.AdministrativeUnit1.on_site.filter(code="01")) == [be]


@pytest.mark.django_db
def test_on_site_is_empty_without_site_configuration(units_01):
    other_site = baker.make(Site)
    with settings.SITE_ID.override(other_site.pk):
        assert not models.AdministrativeUnit1.on_site.exists()


@pytest.mark.django_db
def test_codes_field_resolves_in_each_sites_country(units_01, be_site):
    fr, be = units_01
    form = AdministrativeUnitsForm(data={"admin_units_1": ["01"]})
    assert form.is_valid()
    assert list(form.cleaned_data["admin_units_1"]) == [fr]

    with settings.SITE_ID.override(be_site.pk):
        form = AdministrativeUnitsForm(data={"admin_units_1": ["01"]})
        assert form.is_valid()
        assert list(form.cleaned_data["admin_units_1"]) == [be]


@pytest.mark.django_db
def test_admin_units_1_detail_returns_current_sites_unit(api_client, units_01):
    fr, _ = units_01
    url = reverse("admin-units-1-detail", args=["01"])
    assert api_client.get(url).json()["name"] == fr.name


@pytest.mark.django_db
def test_keep_other_countries_keeps_foreign_unit_and_drops_deselected_local(units_01):
    fr, be = units_01
    organization = baker.make(addressbook_models.Organization)
    organization.admin_units_1.set([fr, be])
    assert keep_other_countries([], organization) == [be]


@pytest.mark.django_db
def test_on_site_regions_follow_the_current_site(units_01, be_site):
    fr, be = units_01
    assert list(models.AdministrativeUnit0.on_site.all()) == [fr.admin_unit_0]
    with settings.SITE_ID.override(be_site.pk):
        assert list(models.AdministrativeUnit0.on_site.all()) == [be.admin_unit_0]


@pytest.mark.django_db
def test_on_site_communes_follow_the_current_site(communes_01, be_site):
    fr, be = communes_01
    assert list(models.Commune.on_site.all()) == [fr]
    with settings.SITE_ID.override(be_site.pk):
        assert list(models.Commune.on_site.all()) == [be]


@pytest.mark.django_db
def test_on_site_countries_follow_the_current_site(site_country, be_site):
    assert list(models.Country.on_site.all()) == [site_country]
    with settings.SITE_ID.override(be_site.pk):
        assert [c.code for c in models.Country.on_site.all()] == ["BE"]


@pytest.mark.django_db
def test_commune_on_site_is_a_single_query(communes_01, django_assert_num_queries):
    with django_assert_num_queries(1):
        list(models.Commune.on_site.all())


@pytest.mark.django_db
def test_on_site_is_empty_without_site_configuration_for_regions_and_communes(
    communes_01,
):
    with settings.SITE_ID.override(baker.make(Site).pk):
        assert not models.AdministrativeUnit0.on_site.exists()
        assert not models.Commune.on_site.exists()


@pytest.mark.django_db
def test_commune_lookups_resolve_in_the_current_sites_country(communes_01, be_site):
    fr, be = communes_01
    assert models.Commune.get_by_insee_code("01001") == fr
    assert models.Commune.get_by_postal_code("01400") == fr
    assert models.Commune.get_by_postal_code("01401") is None
    with settings.SITE_ID.override(be_site.pk):
        assert models.Commune.get_by_insee_code("01001") == be
        assert models.Commune.get_by_postal_code("01401") == be
        assert models.Commune.get_by_postal_code("01400") is None


@pytest.mark.django_db
def test_commune_endpoint_lists_only_current_sites_communes(api_client, communes_01):
    fr, _ = communes_01
    response = api_client.get(reverse("communes-list"))
    assert [c["insee"] for c in response.json()] == [fr.insee]
    assert [c["postal"] for c in response.json()] == [fr.postal]


@pytest.mark.django_db
def test_unit_code_already_used_in_the_country_is_rejected(units_01):
    fr, _ = units_01
    other_region = baker.make(
        models.AdministrativeUnit0, country=fr.admin_unit_0.country
    )
    duplicate = models.AdministrativeUnit1(
        admin_unit_0=other_region, code="01", name="Autre"
    )
    with pytest.raises(ValidationError) as error:
        duplicate.clean()
    assert "code" in error.value.message_dict


@pytest.mark.django_db
def test_unit_code_is_accepted_when_only_another_country_uses_it(units_01):
    fr, be = units_01
    fr.clean()
    be.clean()


@pytest.mark.django_db
def test_load_file_does_not_reuse_a_foreign_unit_with_the_same_code(units_01):
    _, be = units_01
    with patch("builtins.open", mock_open(read_data=CSV)):
        call_command("loadcommunes", "communes.csv")
    commune = models.Commune.objects.get(insee="01001")
    assert commune.admin_unit_1 != be
    assert commune.admin_unit_1.admin_unit_0.country.code == "FR"
    assert models.AdministrativeUnit1.objects.filter(code="01").count() == 2


# eof


@pytest.mark.django_db
def test_codes_field_does_not_render_foreign_unit_as_local_one(units_01):
    fr, be = units_01
    field = AdministrativeUnitsForm().fields["admin_units_1"]
    assert field.prepare_value([be]) == []
    assert field.prepare_value([fr, be]) == ["01"]


##### Geographic configuration ######
WALLONIA = {
    "code": "WA",
    "name": "Wallonie",
    "locale": "fr_BE",
    "country": {"code": "BE", "name": "Belgique"},
    "admin_unit_0": {"label": "Région"},
    "admin_unit_1": {
        "label": "Province",
        "all_label": "Toutes les provinces",
        "mine_label": "Mes provinces",
        "none_label": "Aucune province",
    },
    "commune": {"label": "Commune", "code_label": "Code INS"},
    "postcode": {"label": "Code postal", "length": 4},
    "map": {
        "geocoder": "icar",
        "geocoding_url": "https://geoservices.wallonie.be/geocodeWS/geocode",
        "service_url": settings.LEAFLET_CONFIG["TILES"][0][1],
        "center": {"lat": 50.3149, "long": 5.0085},
    },
}


@pytest.mark.django_db
def test_seed_creates_french_and_walloon_configurations():
    models.GeographicConfiguration.objects.all().delete()
    seed_geographic_configurations(apps, None)
    seed_geographic_configurations(apps, None)
    assert models.GeographicConfiguration.objects.get(code="WA").as_dict() == WALLONIA
    assert models.GeographicConfiguration.objects.get(code="FR").country_id == "FR"
    assert models.GeographicConfiguration.objects.count() == 2


@pytest.mark.django_db
def test_site_configuration_defaults_to_french_configuration(site_country):
    site_config = baker.make(SiteConfiguration, site=baker.make(Site))
    assert site_config.geographic_configuration_id == "FR"


@pytest.mark.django_db
def test_as_dict_returns_the_expected_structure(wallonia):
    assert wallonia.as_dict() == WALLONIA


@pytest.mark.django_db
def test_two_sites_can_share_a_configuration(site_country, be_site):
    other = baker.make(Site)
    baker.make(SiteConfiguration, site=other, geographic_configuration_id="WA")
    assert be_site.configuration.geographic_configuration_id == "WA"
    assert other.configuration.geographic_configuration_id == "WA"
    assert (
        SiteConfiguration.objects.filter(geographic_configuration_id="WA").count() == 2
    )


@pytest.mark.django_db
def test_on_site_does_not_duplicate_units_of_a_country_with_two_configurations(
    units_01, be_site, wallonia
):
    baker.make(
        models.GeographicConfiguration,
        code="FL",
        name="Flandre",
        country=wallonia.country,
        locale="nl_BE",
        geocoder="icar",
        postcode_length=4,
        map_latitude=51,
        map_longitude=4,
    )
    with settings.SITE_ID.override(be_site.pk):
        assert models.AdministrativeUnit1.on_site.filter(code="01").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("locale", ["fr", "fr_be", "FR_FR", "fr-FR", "fr_FRA"])
def test_invalid_locale_is_rejected(wallonia, locale):
    wallonia.locale = locale
    with pytest.raises(ValidationError) as error:
        wallonia.full_clean()
    assert "locale" in error.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("length", [0, 6])
def test_postcode_length_is_limited_to_commune_postal_size(wallonia, length):
    wallonia.postcode_length = length
    with pytest.raises(ValidationError) as error:
        wallonia.full_clean()
    assert "postcode_length" in error.value.message_dict


@pytest.mark.django_db
def test_get_cached_reads_the_database_once(wallonia, django_assert_num_queries):
    assert models.GeographicConfiguration.get_cached("WA") == WALLONIA
    with django_assert_num_queries(0):
        assert models.GeographicConfiguration.get_cached("WA") == WALLONIA


@pytest.mark.django_db
def test_saving_a_configuration_refreshes_the_cache(
    wallonia, django_capture_on_commit_callbacks
):
    models.GeographicConfiguration.get_cached("WA")
    with django_capture_on_commit_callbacks(execute=True):
        wallonia.admin_unit_1_label = "Province wallonne"
        wallonia.save()
    cached = models.GeographicConfiguration.get_cached("WA")
    assert cached["admin_unit_1"]["label"] == "Province wallonne"


@pytest.mark.django_db
def test_renaming_the_country_refreshes_the_cache(
    wallonia, django_capture_on_commit_callbacks
):
    models.GeographicConfiguration.get_cached("WA")
    with django_capture_on_commit_callbacks(execute=True):
        wallonia.country.name = "Belgium"
        wallonia.country.save()
    assert (
        models.GeographicConfiguration.get_cached("WA")["country"]["name"] == "Belgium"
    )


@pytest.mark.django_db
def test_deleting_a_configuration_clears_the_cache(
    wallonia, django_capture_on_commit_callbacks
):
    models.GeographicConfiguration.get_cached("WA")
    wallonia.site_configurations.all().delete()
    with django_capture_on_commit_callbacks(execute=True):
        wallonia.delete()
    with pytest.raises(models.GeographicConfiguration.DoesNotExist):
        models.GeographicConfiguration.get_cached("WA")
