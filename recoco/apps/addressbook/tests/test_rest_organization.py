import pytest
from django.contrib.sites.models import Site
from django.urls import reverse
from model_bakery import baker

from recoco.utils import login

from ...geomatics.models import AdministrativeUnit1, Country
from ..models import Contact, Organization, OrganizationGroup


@pytest.fixture
def acme_organization(current_site):
    organization = baker.make(
        Organization, name="acme corporation", sites=[current_site]
    )
    baker.make(Contact, organization=organization)
    return organization


@pytest.mark.django_db
def test_anonymous_cannot_list_organizations_nor_create(api_client):
    url = reverse("api-addressbook-organization-list")

    response = api_client.get(url)
    assert response.status_code == 403

    response = api_client.post(url, data={})
    assert response.status_code == 403


@pytest.mark.django_db
def test_logged_in_user_cannot_list_organizations_nor_create(api_client):
    with login(api_client):
        url = reverse("api-addressbook-organization-list")

        response = api_client.get(url)
        assert response.status_code == 403

        response = api_client.post(url, data={})
        assert response.status_code == 403


@pytest.mark.django_db
def test_anonymous_cannot_search_organizations(api_client, acme_organization):
    url = reverse("api-addressbook-organization-list")
    response = api_client.get(url, {"search": "acme"})

    assert response.status_code == 403


@pytest.mark.django_db
def test_logged_in_user_cannot_search_organizations(api_client, acme_organization):
    with login(api_client):
        url = reverse("api-addressbook-organization-list")
        response = api_client.get(url, {"search": "acme"})

        assert response.status_code == 403


@pytest.mark.django_db
def test_anonymous_cannot_read_organization(api_client, acme_organization):
    url = reverse("api-addressbook-organization-detail", args=[acme_organization.pk])

    response = api_client.get(url)
    assert response.status_code == 403


@pytest.mark.django_db
def test_logged_in_user_can_read_organization_but_not_update(
    api_client, acme_organization
):
    url = reverse("api-addressbook-organization-detail", args=[acme_organization.pk])

    with login(api_client):
        response = api_client.get(url)
        assert response.status_code == 200

        response = api_client.put(url, data={})
        assert response.status_code == 403

        response = api_client.patch(url, data={})
        assert response.status_code == 403

        response = api_client.delete(url, data={})
        assert response.status_code == 403


@pytest.mark.django_db
def test_create(api_client, staff_user, site_country):
    group = baker.make(OrganizationGroup)
    baker.make(AdministrativeUnit1, code="01", admin_unit_0__country=site_country)
    baker.make(AdministrativeUnit1, code="32", admin_unit_0__country=site_country)
    url = reverse("api-addressbook-organization-list")

    api_client.force_authenticate(staff_user)
    response = api_client.post(
        url, {"group_id": group.id, "name": "orga_name", "admin_units_1": ["01", "32"]}
    )
    assert response.data["group_id"] == group.id
    assert set(response.data["admin_units_1"]) == {"01", "32"}
    assert response.data["name"] == "orga_name"


@pytest.mark.django_db
def test_update(api_client, staff_user, current_site, site_country):
    group = baker.make(OrganizationGroup)
    baker.make(AdministrativeUnit1, code="01", admin_unit_0__country=site_country)
    baker.make(AdministrativeUnit1, code="32", admin_unit_0__country=site_country)
    orga = baker.make(Organization, sites=[current_site])
    url = reverse("api-addressbook-organization-detail", args=[orga.id])

    api_client.force_authenticate(staff_user)
    response = api_client.patch(
        url, {"group_id": group.id, "name": "orga_name", "admin_units_1": ["01", "32"]}
    )
    assert response.data["group_id"] == group.id
    assert set(response.data["admin_units_1"]) == {"01", "32"}
    assert response.data["name"] == "orga_name"


@pytest.mark.django_db
def test_add_sites_to_orga_when_created_same_name(api_client, staff_user):
    site = baker.make(Site)
    organization = baker.make(Organization, name="Services Secrets 91", sites=[site])
    url = reverse("api-addressbook-organization-list")
    api_client.force_authenticate(staff_user)
    response = api_client.post(url, {"name": organization.name})
    assert response.data["id"] == organization.id
    assert response.status_code == 200
    organization.refresh_from_db()
    assert site in organization.sites.all()


@pytest.mark.django_db
def test_create_resolves_code_in_site_country(api_client, staff_user, site_country):
    fr_unit = baker.make(
        AdministrativeUnit1, code="01", admin_unit_0__country=site_country
    )
    baker.make(
        AdministrativeUnit1,
        code="01",
        admin_unit_0__country=baker.make(Country, code="BE"),
    )
    url = reverse("api-addressbook-organization-list")

    api_client.force_authenticate(staff_user)
    response = api_client.post(
        url,
        {
            "group_id": baker.make(OrganizationGroup).pk,
            "name": "orga_name",
            "admin_units_1": ["01"],
        },
    )
    assert response.status_code == 201
    organization = Organization.objects.get(name="orga_name")
    assert list(organization.admin_units_1.all()) == [fr_unit]


@pytest.mark.django_db
def test_update_keeps_units_of_other_country(
    api_client, staff_user, current_site, site_country
):
    be_unit = baker.make(
        AdministrativeUnit1,
        code="01",
        admin_unit_0__country=baker.make(Country, code="BE"),
    )
    fr_unit = baker.make(
        AdministrativeUnit1, code="32", admin_unit_0__country=site_country
    )
    orga = baker.make(Organization, sites=[current_site])
    orga.admin_units_1.add(be_unit)
    url = reverse("api-addressbook-organization-detail", args=[orga.id])

    api_client.force_authenticate(staff_user)
    response = api_client.patch(url, {"admin_units_1": ["32"]})
    assert response.status_code == 200
    assert set(orga.admin_units_1.all()) == {be_unit, fr_unit}


@pytest.mark.django_db
def test_foreign_units_are_not_exposed_as_local_codes(
    api_client, staff_user, current_site, units_01
):
    fr_unit, be_unit = units_01
    orga = baker.make(Organization, sites=[current_site], admin_units_1=[be_unit])
    list_url = reverse("api-addressbook-organization-list")
    detail_url = reverse("api-addressbook-organization-detail", args=[orga.id])

    api_client.force_authenticate(staff_user)
    assert api_client.get(list_url).data["results"][0]["admin_units_1"] == []
    assert api_client.get(detail_url).data["admin_units_1"] == []

    response = api_client.patch(detail_url, {"name": "renamed"})
    assert response.status_code == 200
    assert response.data["admin_units_1"] == []
    assert list(orga.admin_units_1.all()) == [be_unit]
