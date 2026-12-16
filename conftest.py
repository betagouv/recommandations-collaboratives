# global personal configuration of pytest
from datetime import timedelta

import puremagic
import pytest
from cookie_consent.cache import delete_cache
from cookie_consent.models import Cookie, CookieGroup
from django.contrib.auth import models as auth_models
from django.contrib.auth.models import Group, User
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from guardian.shortcuts import assign_perm
from model_bakery import baker
from model_bakery.recipe import Recipe, related
from rest_framework.test import APIClient

from recoco.apps.api_keys.models import ServiceAPIKey
from recoco.apps.geomatics.models import (
    AdministrativeUnit0,
    AdministrativeUnit1,
    Country,
)
from recoco.apps.home.models import SiteConfiguration
from recoco.apps.projects.models import Project, ProjectSite

pytest_plugins = ["recoco.apps.geomatics.fixtures"]


@pytest.fixture(scope="session", autouse=True)
def setup_db(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command("update_permissions")
        # a reused database may have been flushed by transactional tests
        Country.objects.get_or_create(code="FR", defaults={"name": "France"})


@pytest.fixture(scope="session", autouse=True)
def create_site_alias(django_db_setup, django_db_blocker):
    from multisite.models import Alias

    with django_db_blocker.unblock():
        site = Site.objects.filter(domain="example.com").first()
        Alias.objects.get_or_create(site=site, domain="example.com", is_canonical=True)


@pytest.fixture(scope="function")
def api_client():
    return APIClient()


@pytest.fixture
def current_site():
    return Site.objects.filter(domain="example.com").first()


@pytest.fixture
def site_country(current_site):
    # transactional tests flush the country seeded by the migrations
    country, _ = Country.objects.get_or_create(code="FR", defaults={"name": "France"})
    if not SiteConfiguration.objects.filter(site=current_site).exists():
        baker.make(SiteConfiguration, site=current_site, country=country)
    return country


@pytest.fixture
def be_site(db):
    belgium = baker.make(Country, code="BE", name="Belgique")
    site = baker.make(Site)
    baker.make(SiteConfiguration, site=site, country=belgium)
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
def staff_user(current_site):
    staff = baker.make(User)
    staff.profile.sites.add(current_site)
    gstaff, _ = Group.objects.get_or_create(name="example_com_staff")
    staff.groups.add(gstaff)
    return staff


@pytest.fixture
def admin_user(current_site):
    admin = baker.make(User)
    admin.profile.sites.add(current_site)
    gadmin, _ = Group.objects.get_or_create(name="example_com_admin")
    admin.groups.add(gadmin)
    return admin


@pytest.fixture
def service_account(current_site):
    """A bot of the current site: it only authenticates with an API key."""
    user = baker.make(User, is_active=True)
    user.profile.sites.add(current_site)
    user.profile.is_bot = True
    user.profile.save()
    return user


@pytest.fixture
def bot_key(current_site, service_account):
    """A service API key of the current site, whose bot holds no right yet."""
    _, key = ServiceAPIKey.objects.create_key(
        name="svc-bot", user=service_account, site=current_site
    )
    return key


@pytest.fixture
def bot_client(bot_key):
    """An API client authenticated with `bot_key`."""
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Api-Key {bot_key}")
    return client


# -- Project Fixtures
@pytest.fixture
def make_project(request):
    def _make_project(site=None, status="READY", **kwargs):
        default_data = {
            "description": "Super description",
            "location": "SomeWhere",
        }

        default_data.update(**kwargs)

        project = baker.make(Project, **default_data)
        if not site:
            site = get_current_site(request)

        project.project_sites.create(site=site, status=status, is_origin=True)

        return project

    return _make_project


@pytest.fixture
def project_recipe(current_site):
    project_site = Recipe(
        ProjectSite, site=current_site, is_origin=True, status="READY"
    )
    project = Recipe(
        Project,
        description="Super description",
        location="SomeWhere",
        project_sites=related(project_site),
    )
    yield project


@pytest.fixture
def project_draft(request, make_project):
    """Create a project on the current site with status PROPOSED"""
    yield make_project(status="DRAFT")


@pytest.fixture
def project_proposed(request, make_project):
    """Create a project on the current site with status PROPOSED"""
    yield make_project(status="PROPOSED")


@pytest.fixture
def project(request, make_project):
    """Create a project on the current site with status READY"""
    yield make_project(status="READY")


project_ready = project


@pytest.fixture()
def project_reader(project_ready):
    project_reader = baker.make(auth_models.User)
    assign_perm("projects.view_public_notes", project_reader, project_ready)
    return project_reader


@pytest.fixture()
def project_editor(project_ready):
    project_editor = baker.make(auth_models.User)
    assign_perm("projects.view_public_notes", project_editor, project_ready)
    assign_perm("projects.use_public_notes", project_editor, project_ready)
    return project_editor


@pytest.fixture()
def good_file():
    headers = puremagic.magic_header_array
    header = [e for e in headers if e.extension == ".png"][0].byte_match
    return SimpleUploadedFile("img.png", header, content_type="image/png")


@pytest.fixture()
def malicious_file():
    headers = puremagic.magic_header_array
    header = [e for e in headers if e.extension == ".exe"][0].byte_match
    return SimpleUploadedFile("fake-img.png", header, content_type="image/png")


def setup_sesame_cookie(client, user):
    delete_cache()

    # somehow tests are flaky without this
    group, _ = CookieGroup.objects.get_or_create(
        name="Préférences", varname="preferences"
    )
    cookie, _ = Cookie.objects.get_or_create(
        cookiegroup=group,
        name="enable-sesame",
        description="Garde trace de la dernière personne connectée pour autoriser la connexion par lien magique pendant la durée de vie de cookie pour la personne",
    )

    client.cookies.load(
        {
            "cookie_consent": f"preferences={(cookie.created + timedelta(minutes=1)).isoformat()}"
        }
    )
    client.cookies.load({"enable-sesame-user-id": str(user.id)})


# eof
