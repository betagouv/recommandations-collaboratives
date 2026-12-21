import pytest
from django.contrib.sites.models import Site
from django.urls import reverse
from model_bakery import baker

from recoco.utils import login

from ...geomatics.models import AdministrativeUnit1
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
def test_create(api_client, staff_user):
    group = baker.make(OrganizationGroup)
    baker.make(AdministrativeUnit1, code="01")
    baker.make(AdministrativeUnit1, code="32")
    url = reverse("api-addressbook-organization-list")

    api_client.force_authenticate(staff_user)
    response = api_client.post(
        url, {"group_id": group.id, "name": "orga_name", "admin_units_1": ["01", "32"]}
    )
    assert response.data["group_id"] == group.id
    assert set(response.data["admin_units_1"]) == {"01", "32"}
    assert response.data["name"] == "orga_name"


@pytest.mark.django_db
def test_update(api_client, staff_user, current_site):
    group = baker.make(OrganizationGroup)
    baker.make(AdministrativeUnit1, code="01")
    baker.make(AdministrativeUnit1, code="32")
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
