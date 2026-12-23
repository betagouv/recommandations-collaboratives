# encoding: utf-8

"""
Tests for project application

authors: raphael.marvie@beta.gouv.fr, guillaume.libersat@beta.gouv.fr
created: 2021-06-16 17:56:10 CEST
"""

from datetime import date, datetime

import pytest
import reversion
from django.contrib.auth.models import User
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker
from model_bakery.recipe import Recipe
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects
from reversion.models import Version

from recoco.apps.addressbook import models as addressbook_models
from recoco.apps.addressbook.models import Contact
from recoco.apps.demarches_simplifiees import models as ds_models
from recoco.apps.geomatics import models as geomatics
from recoco.apps.hitcount.models import Hit, HitCount
from recoco.apps.home import models as home_models
from recoco.apps.projects import models as projects_models
from recoco.apps.resources import models
from recoco.apps.resources import models as resources_models
from recoco.apps.tasks.models import Task
from recoco.utils import login

########################################################################
# resources
########################################################################

#
# search / list


@pytest.mark.django_db
def test_resource_list_available_for_every_one(client):
    url = reverse("resources-resource-search")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_resource_list_contains_published_resource_title_and_link(request, client):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.PUBLISHED,
        title=" public resource",
    ).make()
    url = reverse("resources-resource-search")
    response = client.get(url)
    assertContains(response, resource.title)
    detail_url = reverse("resources-resource-detail", args=[resource.id])
    assertContains(response, detail_url)


@pytest.mark.django_db
def test_draft_resources_are_not_available_to_non_staff_users(request, client):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.DRAFT,
        title="draft resource",
    ).make()
    url = reverse("resources-resource-search")
    response = client.get(url)
    detail_url = reverse("resources-resource-detail", args=[resource.id])
    assertNotContains(response, detail_url)


@pytest.mark.django_db
def test_draft_resources_are_available_to_staff_users(request, client):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.DRAFT,
        title="a draft resource",
    ).make()
    url = reverse("resources-resource-search")
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)
    detail_url = reverse("resources-resource-detail", args=[resource.id])
    assertContains(response, detail_url)


@pytest.mark.django_db
def test_resource_list_contains_only_resource_with_category(request, client):
    current_site = get_current_site(request)

    category1 = Recipe(models.Category, sites=[current_site]).make()
    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="selected resource",
        status=models.Resource.PUBLISHED,
        category=category1,
    ).make()
    category2 = Recipe(models.Category, sites=[current_site]).make()
    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="unselected resource",
        status=models.Resource.PUBLISHED,
        category=category2,
    ).make()
    url = reverse("resources-resource-search")
    url = f"{url}?cat{category1.id}=true&query=resource"
    response = client.get(url)
    detail_url = reverse("resources-resource-detail", args=[resource1.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource2.id])
    assertNotContains(response, detail_url)


@pytest.mark.django_db
def test_resource_list_contains_only_resource_with_area(request, client, site_country):
    current_site = get_current_site(request)
    departments = Recipe(
        geomatics.AdministrativeUnit1, admin_unit_0__country=site_country
    ).make(_quantity=3)
    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="selected resource",
        status=models.Resource.PUBLISHED,
        admin_units_1=departments[1:],
    ).make()
    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="unselected resource",
        status=models.Resource.PUBLISHED,
        admin_units_1=departments[:1],
    ).make()
    resource_national = Recipe(
        models.Resource,
        sites=[current_site],
        title="national resource",
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-resource-search")
    url = f"{url}?limit_areas=f{departments[0]}&query=resource"

    membership = Recipe(projects_models.ProjectMember).make()
    with login(client, user=membership.member):
        Recipe(
            projects_models.Project,
            sites=[current_site],
            projectmember_set=[membership],
            commune__admin_unit_1=departments[1],
        ).make()
        response = client.get(url)
    detail_url = reverse("resources-resource-detail", args=[resource1.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource_national.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource2.id])
    assertNotContains(response, detail_url)


@pytest.mark.django_db
def test_resource_list_contains_only_resource_with_draft_selected(request, client):
    current_site = get_current_site(request)

    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="selected resource",
        status=models.Resource.DRAFT,
    ).make()
    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="unselected resource",
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-resource-search")
    url = f"{url}?draft=true&query=resource"
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    detail_url = reverse("resources-resource-detail", args=[resource1.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource2.id])
    assertNotContains(response, detail_url)


@pytest.mark.django_db
def test_resource_list_contains_only_resource_with_to_review_selected(request, client):
    current_site = get_current_site(request)

    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="selected resource",
        status=models.Resource.TO_REVIEW,
    ).make()
    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="unselected resource",
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-resource-search")
    url = f"{url}?to_review=true&query=resource"
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    detail_url = reverse("resources-resource-detail", args=[resource1.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource2.id])
    assertNotContains(response, detail_url)


@pytest.mark.django_db
def test_resource_list_contains_only_resource_with_expired_selected(request, client):
    current_site = get_current_site(request)

    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="selected resource",
        status=models.Resource.PUBLISHED,
        expires_on="1970-01-01",
    ).make()
    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="unselected resource",
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-resource-search")
    url = f"{url}?expired=true&query=resource"
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    detail_url = reverse("resources-resource-detail", args=[resource1.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource2.id])
    assertNotContains(response, detail_url)


@pytest.mark.django_db
def test_resource_list_contains_only_uncategorized(current_site, client):
    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="uncategorized resource",
        status=models.Resource.PUBLISHED,
        category=None,
    ).make()

    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="categorized resource",
        status=models.Resource.PUBLISHED,
        category__sites=[current_site],
    ).make()

    resource1_url = reverse("resources-resource-detail", args=[resource1.id])
    resource2_url = reverse("resources-resource-detail", args=[resource2.id])

    response = client.get(
        f"{reverse('resources-resource-search')}?no_category=true&query=resource"
    )
    assertContains(response, resource1_url)
    assertNotContains(response, resource2_url)

    response = client.get(
        f"{reverse('resources-resource-search')}?no_category=false&query=resource"
    )
    assertContains(response, resource2_url)
    assertContains(response, resource1_url)


@pytest.mark.django_db
def test_resource_list_contains_only_published(current_site, client):
    resource1 = Recipe(
        models.Resource,
        sites=[current_site],
        title="published resource",
        status=models.Resource.PUBLISHED,
    ).make()

    resource2 = Recipe(
        models.Resource,
        sites=[current_site],
        title="draft resource",
        status=models.Resource.DRAFT,
    ).make()

    response = client.get(
        f"{reverse('resources-resource-search')}?published=true&query=resource"
    )

    detail_url = reverse("resources-resource-detail", args=[resource1.id])
    assertContains(response, detail_url)
    detail_url = reverse("resources-resource-detail", args=[resource2.id])
    assertNotContains(response, detail_url)


#
# duplication


@pytest.mark.django_db
def test_duplication_creates_new_resource(request, client, current_site):
    old_resource = Recipe(
        models.Resource,
        status=models.Resource.PUBLISHED,
        sites=[get_current_site(request), Recipe(Site).make()],
        title="A Nice title",
        expires_on=date(2022, 12, 12),
        created_by=Recipe(User).make(),
        imported_from="https://toto.com",
        category=Recipe(resources_models.Category).make(),
        subtitle="sous-titre",
        summary="ceci est un résumé",
        content="ceci est un contenu",
        support_orga="Organisation porteuse",
    ).make()
    old_resource.tags.set("tag1 tag2")
    url = reverse("resources-resource-duplicate", args=[old_resource.id])

    with login(client, groups=["example_com_advisor"]) as user:
        response = client.post(url, follow=True)
        assert response.status_code == 200
        last_url, status_code = response.redirect_chain[-1]
        assert status_code == 302

        assert models.Resource.objects.count() == 2

        new_resource = models.Resource.objects.exclude(id=old_resource.id).first()

        assert (
            last_url
            == f"{reverse('resources-resource-update', args=[new_resource.id])}?is_duplicate=true"
        )

        assert new_resource.site_origin == current_site
        assert new_resource.status == models.Resource.DRAFT
        assert new_resource.expires_on is None
        assert new_resource.created_by == user
        assert new_resource.imported_from == old_resource.imported_from
        assert new_resource.category == old_resource.category
        assert new_resource.title == old_resource.title
        assert new_resource.subtitle == old_resource.subtitle
        assert new_resource.summary == old_resource.summary
        assert new_resource.content == old_resource.content
        assert new_resource.support_orga == old_resource.support_orga

        assert list(new_resource.tags.all()) == list(old_resource.tags.all())
        assert list(new_resource.sites.all()) == [current_site]


@pytest.mark.django_db
def test_duplication_creates_new_ds_resource_mapping(request, client, current_site):
    old_resource = Recipe(
        models.Resource,
        status=models.Resource.PUBLISHED,
        sites=[current_site],
        title="A Nice title",
        created_by=baker.make(User),
        category=baker.make(resources_models.Category),
    ).make()
    dep = Recipe(geomatics.AdministrativeUnit1).make()
    ds_resource = Recipe(
        ds_models.DSResource,
        name="initial_name",
        schema='{"field": "this is a json"}',
        resource=old_resource,
    ).make()
    ds_resource.admin_units_1.set([dep])
    ds_mapping = Recipe(
        ds_models.DSMapping,
        ds_resource=ds_resource,
        site=current_site,
        mapping='{"other": "json file"}',
    ).make()
    url = reverse("resources-resource-duplicate", args=[old_resource.id])

    with login(client, groups=["example_com_advisor"]):
        response = client.post(url, follow=True)
        assert response.status_code == 200
        last_url, status_code = response.redirect_chain[-1]
        assert status_code == 302

        assert models.Resource.objects.count() == 2

        new_resource = models.Resource.objects.exclude(id=old_resource.id).first()

        assert (
            last_url
            == f"{reverse('resources-resource-update', args=[new_resource.id])}?is_duplicate=true"
        )

        assert ds_models.DSResource.objects.filter(resource=new_resource).count() == 1
        new_ds_resource = ds_models.DSResource.objects.filter(
            resource=new_resource
        ).first()
        assert new_ds_resource is not None
        assert new_ds_resource.schema == ds_resource.schema
        assert ds_resource.name in new_ds_resource.name
        assert set(new_ds_resource.admin_units_1.all()) == set(
            ds_resource.admin_units_1.all()
        )

        assert (
            ds_models.DSMapping.objects.filter(ds_resource=new_ds_resource).count() == 1
        )
        new_mapping = ds_models.DSMapping.objects.filter(
            ds_resource=new_ds_resource
        ).first()
        assert new_mapping.mapping == ds_mapping.mapping
        assert new_mapping.site == ds_mapping.site
        assert new_mapping.ds_resource == new_ds_resource


@pytest.mark.django_db
def test_duplication_needs_permission(request, client, current_site):
    old_resource = Recipe(
        models.Resource,
        status=models.Resource.PUBLISHED,
        sites=[get_current_site(request)],
        title="A Nice title",
    ).make()
    url = reverse("resources-resource-duplicate", args=[old_resource.id])

    with login(client):
        response = client.post(url, follow=True)
        assert response.status_code == 403
        assert models.Resource.objects.count() == 1


@pytest.mark.django_db
def test_duplication_not_available_across_sites(request, client):
    """Regression test (IDOR): DuplicateResourceView looks up the resource to
    copy via the unscoped default manager, so a manager on site A can clone a
    draft resource that only belongs to site B."""
    other_site = Site.objects.create(domain="other-tenant6.example.com")
    old_resource = Recipe(
        models.Resource,
        sites=[other_site],
        status=models.Resource.DRAFT,
    ).make()
    url = reverse("resources-resource-duplicate", args=[old_resource.id])

    with login(client, groups=["example_com_staff"]):
        response = client.post(url, follow=True)

    assert response.status_code == 404
    assert models.Resource.objects.count() == 1


@pytest.mark.django_db
def test_duplicate_resource_cross_tenant_is_forbidden(request, client):
    """A resource manager on site A must not be able to duplicate a resource
    that only belongs to site B into site A."""
    other_site = baker.make(Site)
    resource = baker.make(models.Resource, sites=[other_site])

    url = reverse("resources-resource-duplicate", args=[resource.id])

    with login(client, groups=["example_com_staff"]):
        response = client.post(url)

    assert response.status_code == 404
    assert models.Resource.objects.count() == 1


#
# details


@pytest.mark.django_db
def test_public_resource_detail_available_for_all_users(request, client):
    resource = Recipe(
        models.Resource,
        status=models.Resource.PUBLISHED,
        sites=[get_current_site(request)],
        title="A Nice title",
    ).make()
    url = reverse("resources-resource-detail", args=[resource.id])
    response = client.get(url)

    assert response.status_code == 200
    assertContains(response, resource.title)


@pytest.mark.django_db
def test_draft_resource_not_visible_to_common_authenticated_user(request, client):
    site = get_current_site(request)
    resource = Recipe(
        models.Resource, sites=[site], status=models.Resource.DRAFT
    ).make()

    url = reverse("resources-resource-detail", args=[resource.id])

    response = client.get(url)
    assert response.status_code == 302

    with login(client):
        response = client.get(url)
    assert response.status_code == 403


@pytest.mark.django_db
def test_draft_resource_visible_to_resource_manager(request, client):
    site = get_current_site(request)
    resource = Recipe(
        models.Resource, sites=[site], status=models.Resource.DRAFT
    ).make()

    url = reverse("resources-resource-detail", args=[resource.id])

    with login(client, groups=["example_com_staff"]):
        response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_resource_detail_not_visible_across_sites(request, client):
    other_site = Site.objects.create(domain="other.example.com", name="other")
    resource = Recipe(
        models.Resource,
        sites=[other_site],
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-resource-detail", args=[resource.id])

    response = client.get(url)
    assert response.status_code == 404

    with login(client):
        response = client.get(url)
    assert response.status_code == 404


@pytest.mark.django_db
def test_resource_detail_not_visible_on_non_default_site(request, client, settings):
    """A resource is only visible on the site(s) it is linked to. Since the
    resource here is only linked to `other_site`, requesting it while the
    current site is still the default one must 404, even though the
    resource itself is published.
    """
    other_site = Site.objects.create(
        domain="other-tenant.example.com", name="other tenant"
    )
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, other_site.domain]

    resource = Recipe(
        models.Resource,
        sites=[other_site],
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-resource-detail", args=[resource.id])
    response = client.get(url)
    assert response.status_code == 404


@pytest.mark.django_db
def test_resource_detail_contains_update_for_authorized_user(request, client):
    site = get_current_site(request)
    resource = Recipe(models.Resource, sites=[site]).make()
    url = reverse("resources-resource-detail", args=[resource.id])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)
    update_url = reverse("resources-resource-update", args=[resource.id])
    assertContains(response, update_url)


@pytest.mark.django_db
def test_resource_detail_does_not_contain_update_for_common_user(request, client):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.PUBLISHED,
    ).make()
    url = reverse("resources-resource-detail", args=[resource.id])
    with login(client):
        response = client.get(url)
    update_url = reverse("resources-resource-update", args=[resource.id])
    assertNotContains(response, update_url)


@pytest.mark.django_db
def test_resource_detail_contacts_to_display(request, client):
    site = get_current_site(request)
    resource = Recipe(
        models.Resource,
        sites=[site],
        status=models.Resource.PUBLISHED,
    ).make()

    contact = Recipe(Contact).make()

    url = reverse("resources-resource-detail", args=[resource.id])

    with login(client) as user:
        response = client.get(url)
        assert response.context["contacts_to_display"] == []

        hitcount = baker.make(
            HitCount, site=site, content_object=contact, context_object=resource
        )
        baker.make(Hit, hitcount=hitcount, user=user)

        response = client.get(url)
        assert response.context["contacts_to_display"] == [contact.id]


@pytest.mark.django_db
def test_resource_detail_contacts_limited_to_project_department(
    client, current_site, make_project, department_01, department_with_id_1
):
    local_contact = baker.make(
        Contact, site=current_site, organization__admin_units_1=[department_01]
    )
    other_contact = baker.make(
        Contact, site=current_site, organization__admin_units_1=[department_with_id_1]
    )
    resource = baker.make(
        models.Resource,
        sites=[current_site],
        status=models.Resource.PUBLISHED,
        contacts=[local_contact, other_contact],
    )
    membership = baker.make(projects_models.ProjectMember)
    make_project(projectmember_set=[membership], commune__admin_unit_1=department_01)

    with login(client, user=membership.member):
        response = client.get(reverse("resources-resource-detail", args=[resource.id]))

    assert list(response.context["contacts"]) == [local_contact]


@pytest.mark.django_db
def test_resource_detail_ds_prefill_button(request, client):
    site = get_current_site(request)
    resource = Recipe(
        models.Resource,
        sites=[site],
        status=models.Resource.PUBLISHED,
    ).make()
    Recipe(
        ds_models.DSResource,
        resource=resource,
        schema={"number": 42},
    ).make()
    Recipe(Task, resource=resource).make()

    url = reverse("resources-resource-detail", args=[resource.id])

    with login(client):
        response = client.get(url)
        assert response.context["resource"].has_dsresource


#
# create


@pytest.mark.resource_create
@pytest.mark.django_db
def test_create_resource_not_available_for_non_switchtender_users(client):
    url = reverse("resources-resource-create")
    with login(client):
        response = client.get(url)
    assert response.status_code == 403


@pytest.mark.resource_create
@pytest.mark.django_db
def test_create_resource_available_for_authorized_users(client):
    url = reverse("resources-resource-create")
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)
    assert response.status_code == 200
    assertContains(response, 'form id="form-resource"')


@pytest.mark.resource_create
@pytest.mark.django_db
def test_create_new_resource_and_redirect(request, client):
    data = {
        "title": "a title",
        "subtitle": "a sub title",
        "status": 0,
        "summary": "a summary",
        "tags": "#tag",
        "content": "this is some content",
        "support_orga": "Big Brother",
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(reverse("resources-resource-create"), data=data)

    assert response.status_code == 302

    resource = models.Resource.on_site.all()[0]
    assert resource.content == data["content"]
    assert resource.site_origin == get_current_site(request)


@pytest.mark.django_db
def test_create_resource_selects_departments_by_code(
    client, current_site, department_01, department_with_id_1
):
    corse = baker.make(geomatics.AdministrativeUnit1, id=3, code="2A")
    data = {
        "title": "a title",
        "status": 0,
        "content": "this is some content",
        "admin_units_1": ["01", "2A"],
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(reverse("resources-resource-create"), data=data)

    assert response.status_code == 302
    resource = models.Resource.on_site.get()
    assert set(resource.admin_units_1.all()) == {department_01, corse}


########################################################################
# update
########################################################################


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_not_available_for_non_staff(request, client):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()

    url = reverse("resources-resource-update", args=[resource.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_available_for_staff(request, client):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()

    url = reverse("resources-resource-update", args=[resource.id])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 200
    assertContains(response, 'form id="form-resource"')


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_not_available_across_sites(request, client):
    """Regression test (IDOR): resource_update looks up Resource via the
    unscoped default manager, guarded only by manage_resources.
    A manager on site A can open (and, on submit, silently
    clone via make_clone()) a draft that only belongs to site B."""
    other_site = Site.objects.create(domain="other-tenant2.example.com")
    resource = Recipe(
        models.Resource,
        sites=[other_site],
        site_origin=other_site,
        status=models.Resource.DRAFT,
    ).make()

    url = reverse("resources-resource-update", args=[resource.id])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_with_department_codes(request, client, site_country):
    """Departments are posted as codes ("33", "2A"), not PKs."""
    current_site = get_current_site(request)
    dept_33 = baker.make(
        geomatics.AdministrativeUnit1,
        id=37,
        code="33",
        admin_unit_0__country=site_country,
    )
    baker.make(
        geomatics.AdministrativeUnit1,
        id=33,
        code="37",
        admin_unit_0__country=site_country,
    )
    dept_2a = baker.make(
        geomatics.AdministrativeUnit1, code="2A", admin_unit_0__country=site_country
    )
    resource = baker.make(
        models.Resource, sites=[current_site], status=models.Resource.PUBLISHED
    )

    url = reverse("resources-resource-update", args=[resource.id])
    data = {
        "title": "a title",
        "subtitle": "a sub title",
        "status": 0,
        "summary": "a summary",
        "tags": "#tag",
        "content": "this is some updated content",
        "support_orga": "New Big Brother",
        "admin_units_1": ["33", "2A"],
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(url, data=data)

    assert response.status_code == 302
    assert set(resource.admin_units_1.all()) == {dept_33, dept_2a}


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_picks_site_country_unit_and_keeps_foreign_one(
    request, client, site_country
):
    current_site = get_current_site(request)
    be_country = baker.make(geomatics.Country, code="BE", name="Belgique")
    fr_unit = baker.make(
        geomatics.AdministrativeUnit1, code="01", admin_unit_0__country=site_country
    )
    be_unit = baker.make(
        geomatics.AdministrativeUnit1, code="01", admin_unit_0__country=be_country
    )
    resource = baker.make(
        models.Resource,
        sites=[current_site],
        status=models.Resource.PUBLISHED,
        admin_units_1=[be_unit],
    )

    url = reverse("resources-resource-update", args=[resource.id])
    data = {
        "title": "a title",
        "status": 0,
        "content": "this is some updated content",
        "admin_units_1": ["01"],
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(url, data=data)

    assert response.status_code == 302
    assert set(resource.admin_units_1.all()) == {fr_unit, be_unit}


@pytest.mark.django_db
def test_resource_search_limit_area_ignores_other_country_code(
    request, client, site_country
):
    current_site = get_current_site(request)
    be_country = baker.make(geomatics.Country, code="BE", name="Belgique")
    fr_unit = baker.make(
        geomatics.AdministrativeUnit1, code="01", admin_unit_0__country=site_country
    )
    be_unit = baker.make(
        geomatics.AdministrativeUnit1, code="01", admin_unit_0__country=be_country
    )
    resource_fr = Recipe(
        models.Resource,
        sites=[current_site],
        status=models.Resource.PUBLISHED,
        admin_units_1=[fr_unit],
    ).make()
    resource_be = Recipe(
        models.Resource,
        sites=[current_site],
        status=models.Resource.PUBLISHED,
        admin_units_1=[be_unit],
    ).make()
    resource_national = Recipe(
        models.Resource, sites=[current_site], status=models.Resource.PUBLISHED
    ).make()

    url = f"{reverse('resources-resource-search')}?limit_area=01"
    response = client.get(url)

    assertContains(
        response, reverse("resources-resource-detail", args=[resource_fr.id])
    )
    assertContains(
        response, reverse("resources-resource-detail", args=[resource_national.id])
    )
    assertNotContains(
        response, reverse("resources-resource-detail", args=[resource_be.id])
    )


@pytest.mark.django_db
def test_resource_detail_contacts_filtered_by_department_code(request, client):
    """Local contacts are matched on the project's department code, not id."""
    site = get_current_site(request)
    dept_wrong = baker.make(geomatics.AdministrativeUnit1, id=33, code="37")
    dept_expected = baker.make(geomatics.AdministrativeUnit1, id=37, code="33")
    resource = Recipe(
        models.Resource, sites=[site], status=models.Resource.PUBLISHED
    ).make()
    org_wrong = baker.make(addressbook_models.Organization, admin_units_1=[dept_wrong])
    org_expected = baker.make(
        addressbook_models.Organization, admin_units_1=[dept_expected]
    )
    contact_wrong = baker.make(Contact, site=site, organization=org_wrong)
    contact_expected = baker.make(Contact, site=site, organization=org_expected)
    resource.contacts.set([contact_wrong, contact_expected])

    membership = Recipe(projects_models.ProjectMember).make()
    with login(client, user=membership.member):
        Recipe(
            projects_models.Project,
            sites=[site],
            projectmember_set=[membership],
            commune__admin_unit_1=dept_expected,
        ).make()
        response = client.get(reverse("resources-resource-detail", args=[resource.id]))

    assert list(response.context["contacts"]) == [contact_expected]


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_from_origin_site_and_redirect(request, client):
    current_site = get_current_site(request)
    resource = baker.make(models.Resource, sites=[current_site])
    resource.site_origin = current_site
    resource.sites.add(current_site)
    resource.save()

    previous_update = resource.updated_on

    url = reverse("resources-resource-update", args=[resource.id])

    data = {
        "title": "a title",
        "subtitle": "a sub title",
        "status": 0,
        "summary": "a summary",
        "tags": "#tag",
        "content": "this is some updated content",
        "support_orga": "New Big Brother",
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(url, data=data)

    assert response.status_code == 302

    resource.refresh_from_db()
    assert resource.content == data["content"]
    assert resource.updated_on > previous_update


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_from_non_origin_site_does_not_duplicate_with_get(
    request, client
):
    original_resource = baker.make(models.Resource)
    current_site = get_current_site(request)
    other_site = baker.make(Site)

    original_resource.sites.add(current_site, other_site)
    original_resource.site_origin = other_site

    original_resource.save()

    assert models.Resource.objects.all().count() == 1

    url = reverse("resources-resource-update", args=[original_resource.id])

    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 200
    assert models.Resource.objects.all().count() == 1


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_from_non_origin_site_with_invalid_form(request, client):
    original_resource = Recipe(models.Resource).make()
    current_site = get_current_site(request)
    other_site = Recipe(Site).make()

    original_resource.sites.add(current_site, other_site)
    original_resource.site_origin = other_site
    previous_update = timezone.now()
    original_resource.updated_on = previous_update
    original_content = "this is some original content"
    original_resource.content = original_content

    original_resource.save()

    assert models.Resource.objects.all().count() == 1

    url = reverse("resources-resource-update", args=[original_resource.id])

    bad_data = {
        "titl": 1,
        "subtitl": 2,
        "statu": 0,
        "summar": "a summary",
        "tag": "#tag",
        "conten": "this is some badly formatted content",
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(url, data=bad_data)

    assert response.status_code == 200

    assert original_resource.content == original_content
    assert models.Resource.objects.all().count() == 1


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_from_non_origin_site_and_redirect(request, client):
    original_resource = baker.make(models.Resource)
    current_site = get_current_site(request)
    other_site = baker.make(Site)
    additional_site = baker.make(Site)

    original_resource.sites.add(current_site, other_site, additional_site)
    original_resource.site_origin = other_site
    previous_update = timezone.now()
    original_resource.updated_on = previous_update
    original_content = "this is some original content"
    original_resource.content = original_content
    original_resource.tags.add("tag1")
    original_resource.tags.add("tag2")

    original_resource.save()

    assert models.Resource.objects.all().count() == 1

    url = reverse("resources-resource-update", args=[original_resource.id])

    updated_data = {
        "title": "a title",
        "subtitle": "a sub title",
        "status": 0,
        "summary": "a summary",
        "content": "this is some updated content",
        "tags": "tag2",
    }

    with login(client, groups=["example_com_staff"]):
        response = client.post(url, data=updated_data)

    assert response.status_code == 302

    original_resource.refresh_from_db()
    assert original_resource.content == original_content
    assert original_resource.updated_on == previous_update
    assert other_site in original_resource.sites.all()
    assert additional_site in original_resource.sites.all()
    assert current_site not in original_resource.sites.all()
    assert original_resource.site_origin == other_site
    assert original_resource.sites.count() == 2

    new_resource = models.Resource.on_site.get()
    assert new_resource != original_resource
    assert new_resource.content == updated_data["content"]
    assert other_site not in new_resource.sites.all()
    assert additional_site not in new_resource.sites.all()
    assert new_resource.sites.count() == 1
    assert current_site in new_resource.sites.all()
    assert new_resource.tags.get().name == "tag2"
    assert new_resource.site_origin == current_site


@pytest.mark.resource_update
@pytest.mark.django_db
def test_update_resource_cross_tenant_is_forbidden(request, client):
    """A resource manager on site A must not be able to edit a resource that
    only belongs to site B, even though `sites.manage_resources` is granted
    at the site level."""
    other_site = baker.make(Site)
    resource = baker.make(models.Resource, sites=[other_site])
    original_content = resource.content

    url = reverse("resources-resource-update", args=[resource.id])

    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 404

    data = {
        "title": "hacked title",
        "subtitle": "a sub title",
        "status": 0,
        "summary": "a summary",
        "tags": "#tag",
        "content": "cross tenant content injection",
        "support_orga": "Attacker Corp",
    }

    with login(client, groups=["example_com_staff"], username="test2"):
        response = client.post(url, data=data)

    assert response.status_code == 404

    resource.refresh_from_db()
    assert resource.content == original_content


########################################################################
# delete
########################################################################


@pytest.mark.resource_delete
@pytest.mark.django_db
def test_delete_resource_not_available_for_non_staff_users(client, request):
    resource = baker.make(models.Resource)
    current_site = get_current_site(request)
    resource.sites.add(current_site)

    url = reverse("resources-resource-delete", args=[resource.pk])
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.resource_delete
@pytest.mark.django_db
def test_delete_resource_referenced_available_for_staff(client, request):
    resource = baker.make(models.Resource)
    current_site = get_current_site(request)
    resource.sites.add(current_site)

    url = reverse("resources-resource-delete", args=(resource.pk,))
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 200
    assertContains(response, 'form id="form-resource-delete"')
    assert models.Resource.objects.all().count() == 1


@pytest.mark.resource_delete
@pytest.mark.django_db
def test_delete_resource_shared_and_redirect(client, request):
    resource = baker.make(models.Resource)
    current_site = get_current_site(request)
    other_site = baker.make(Site)
    resource.sites.add(current_site)
    resource.sites.add(other_site)

    assert resource.sites.count() == 2

    url = reverse("resources-resource-delete", args=(resource.pk,))
    with login(client, groups=["example_com_staff"]):
        response = client.post(url)

    assert response.status_code == 302

    resource.refresh_from_db()
    assert resource.sites.count() == 1
    assert current_site not in resource.sites.all()
    assert other_site in resource.sites.all()
    assert resource.deleted is None


@pytest.mark.resource_delete
@pytest.mark.django_db
def test_delete_resource_non_shared_and_redirect(client, request):
    resource = baker.make(models.Resource)
    current_site = get_current_site(request)
    resource.sites.add(current_site)

    assert resource.sites.count() == 1

    url = reverse("resources-resource-delete", args=(resource.pk,))
    with login(client, groups=["example_com_staff"]):
        response = client.post(url)

    assert response.status_code == 302

    resource.refresh_from_db()
    assert resource.sites.count() == 0
    assert resource.deleted is not None


@pytest.mark.resource_delete
@pytest.mark.django_db
def test_delete_resource_cross_tenant_is_forbidden(client, request):
    """A resource manager on site A must not be able to delete a resource
    that only belongs to site B."""
    other_site = baker.make(Site)
    resource = baker.make(models.Resource, sites=[other_site])

    url = reverse("resources-resource-delete", args=(resource.pk,))
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 404

    with login(client, groups=["example_com_staff"], username="test2"):
        response = client.post(url)

    assert response.status_code == 404

    resource.refresh_from_db()
    assert resource.deleted is None
    assert other_site in resource.sites.all()


#
# history
@pytest.mark.django_db
def test_resource_history_not_available_for_common_user(request, client):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()
    url = reverse("resources-resource-history", args=[resource.id])
    with login(client):
        response = client.get(url)
        assert response.status_code == 403


@pytest.mark.django_db
def test_resource_history_available_for_authorized_user(request, client):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()
    url = reverse("resources-resource-history", args=[resource.id])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)
        assert response.status_code == 200


@pytest.mark.django_db
def test_resource_history_reversion_not_available_for_common_user(request, client):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()
    url = reverse("resources-resource-history-restore", args=[resource.id, 2])
    with login(client):
        response = client.get(url)
        assert response.status_code == 403


@pytest.mark.django_db
def test_resource_history_creates_revision(request, client):
    resource = Recipe(
        models.Resource,
        category__sites=[get_current_site(request)],
        sites=[get_current_site(request)],
    ).make()

    url = reverse("resources-resource-update", args=[resource.id])

    data = {
        "title": "a title",
        "subtitle": "a sub title",
        "status": 0,
        "summary": "a summary",
        "tags": "#tag",
        "content": "this is some content",
    }

    with login(client, groups=["example_com_staff"]):
        client.post(url, data=data)

    assert Version.objects.get_for_object(resource).count() == 1


@pytest.mark.django_db
def test_resource_history_not_available_across_sites(request, client):
    """Regression test (IDOR): ResourceHistoryCompareView uses the unscoped
    default manager, so a manager on site A can view the revision history of
    a resource that only belongs to site B."""
    other_site = Site.objects.create(domain="other-tenant3.example.com")
    resource = Recipe(models.Resource, sites=[other_site]).make()
    url = reverse("resources-resource-history", args=[resource.id])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)
    assert response.status_code == 404


@pytest.mark.django_db
def test_resource_history_restore_not_available_across_sites(request, client):
    """Regression test (IDOR): ResourceHistoryRestoreView uses the unscoped
    default manager, so a manager on site A can restore a revision of a
    resource that only belongs to site B."""
    other_site = Site.objects.create(domain="other-tenant4.example.com")
    resource = Recipe(models.Resource, title="first", sites=[other_site]).make()

    with transaction.atomic(), reversion.create_revision():
        resource.save()
    with transaction.atomic(), reversion.create_revision():
        resource.title = "hello"
        resource.save()

    version = Version.objects.get_for_object(resource).last()

    url = reverse("resources-resource-history-restore", args=[resource.id, version.pk])
    with login(client, groups=["example_com_staff"]):
        response = client.post(url)
    assert response.status_code == 404


@pytest.mark.django_db
def test_resource_history_reversion_available_for_authorized_user(request, client):
    resource = Recipe(
        models.Resource,
        title="first",
        category__sites=[get_current_site(request)],
        sites=[get_current_site(request)],
    ).make()

    with transaction.atomic(), reversion.create_revision():
        resource.save()

    with transaction.atomic(), reversion.create_revision():
        resource.title = "hello"
        resource.save()

    assert Version.objects.get_for_object(resource).count() == 2
    version = Version.objects.get_for_object(resource).last()

    url = reverse("resources-resource-history-restore", args=[resource.id, version.pk])
    with login(client, groups=["example_com_staff"]):
        response = client.post(url)
        assert response.status_code == 302

    resource.refresh_from_db()

    assert resource.title == "first"
    assert Version.objects.get_for_object(resource).count() == 3


@pytest.mark.django_db
def test_resource_history_restore_cross_tenant_is_forbidden(request, client):
    """A resource manager on site A must not be able to revert a revision on
    a resource that only belongs to site B."""
    other_site = baker.make(Site)
    resource = Recipe(models.Resource, title="first", sites=[other_site]).make()

    with transaction.atomic(), reversion.create_revision():
        resource.save()

    with transaction.atomic(), reversion.create_revision():
        resource.title = "hello"
        resource.save()

    version = Version.objects.get_for_object(resource).last()

    url = reverse("resources-resource-history-restore", args=[resource.id, version.pk])
    with login(client, groups=["example_com_staff"]):
        response = client.post(url)

    assert response.status_code == 404

    resource.refresh_from_db()
    assert resource.title == "hello"


########################################################################
# Resource searching
########################################################################


@pytest.mark.django_db
def test_search_resources_without_query(request):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()
    unmatched = models.Resource.search()
    assert resource in unmatched


@pytest.mark.django_db
def test_search_resources_do_not_match_query(request):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()
    unmatched = models.Resource.search(query="notfound")
    assert resource not in unmatched


@pytest.mark.django_db
def test_search_resources_by_tag(request):
    resource = Recipe(models.Resource, sites=[get_current_site(request)]).make()
    resource.tags.add("atag")
    resource.save()

    matched = models.Resource.search(query="atag")
    assert resource in matched


@pytest.mark.django_db
def test_search_resources_by_summary(request):
    resource = Recipe(
        models.Resource, sites=[get_current_site(request)], summary="a summary"
    ).make()
    matched = models.Resource.search(query="summa")
    assert resource in matched


@pytest.mark.django_db
def test_search_resources_by_title(request):
    resource = Recipe(
        models.Resource, sites=[get_current_site(request)], title="a title"
    ).make()
    matched = models.Resource.search(query="titl")
    assert resource in matched


@pytest.mark.django_db
def test_search_resources_by_content(request):
    resource = Recipe(
        models.Resource, sites=[get_current_site(request)], content="some content..."
    ).make()
    matched = models.Resource.search(query="cont")
    assert resource in matched


@pytest.mark.django_db
def test_search_resources_by_category(request):
    # categories are search like: any category that fits
    categories = [
        Recipe(models.Category, sites=[get_current_site(request)]).make(),
        Recipe(models.Category, sites=[get_current_site(request)]).make(),
    ]
    resources = [
        Recipe(
            models.Resource, sites=[get_current_site(request)], category=category
        ).make()
        for category in categories
    ]
    matched = models.Resource.search(categories=categories)
    assert set(resources) == set(matched)


########################################################################
# Bookmarking a resource
########################################################################


@pytest.mark.django_db
def test_bookmark_create_not_available_across_sites(request, client):
    """Regression test (IDOR): create_bookmark looks up Resource via the
    unscoped default manager, so any authenticated user can bookmark (and
    thus read) a resource that only belongs to another site."""
    other_site = Site.objects.create(domain="other-tenant5.example.com")
    resource = Recipe(
        models.Resource,
        sites=[other_site],
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-bookmark-create", args=[resource.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_bookmark_create_not_available_for_draft_resource(current_site, client):
    """Regression test (IDOR): create_bookmark did not check the resource
    status/permissions, so any authenticated user could bookmark (and thus
    read the title of) a draft resource they should not be able to see."""
    resource = Recipe(
        models.Resource,
        sites=[current_site],
        status=models.Resource.DRAFT,
    ).make()

    url = reverse("resources-bookmark-create", args=[resource.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_bookmark_create_available_for_draft_resource_with_manage_permission(
    current_site, client
):
    resource = Recipe(
        models.Resource,
        sites=[current_site],
        status=models.Resource.DRAFT,
    ).make()

    url = reverse("resources-bookmark-create", args=[resource.id])
    with login(client, is_staff=True, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_user_has_access_to_page_for_bookmark_with_notes(request, client):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-bookmark-create", args=[resource.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 200
    # assertContains(response, 'form id="form-create-bookmark"')


@pytest.mark.django_db
def test_user_bookmarks_a_resource(request, client):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.PUBLISHED,
    ).make()

    url = reverse("resources-bookmark-create", args=[resource.id])
    with login(client) as user:
        data = {"comments": "some nice comments"}
        response = client.post(url, data=data)

    # a new bookmark is created
    bookmark = models.Bookmark.objects.all()[0]
    assert bookmark.created_by == user
    assert bookmark.resource == resource
    assert bookmark.comments == data["comments"]
    # user is redirected to resource details
    newurl = reverse("resources-resource-detail", args=[resource.id])
    assertRedirects(response, newurl)


@pytest.mark.django_db
def test_user_refresh_bookmark_of_a_resource(request, client):
    site = get_current_site(request)
    with login(client) as user:
        bookmark = Recipe(
            models.Bookmark,
            site=site,
            created_by=user,
            deleted=datetime.now(),
            resource__status=models.Resource.PUBLISHED,
            resource__sites=[site],
        ).make()
        url = reverse("resources-bookmark-create", args=[bookmark.resource_id])
        data = {"comments": "some nice comments"}
        response = client.post(url, data=data)

    # existing deleted bookmark is reactivated
    updated_bookmark = models.Bookmark.objects.all()[0]
    assert updated_bookmark == bookmark
    assert updated_bookmark.comments == data["comments"]
    # user is redirected to resource details
    newurl = reverse("resources-resource-detail", args=[bookmark.resource_id])
    assertRedirects(response, newurl)


@pytest.mark.django_db
def test_user_deletes_a_personal_bookmark(request, client):
    site = get_current_site(request)
    with login(client) as user:
        bookmark = Recipe(
            models.Bookmark,
            site=site,
            created_by=user,
            resource__status=models.Resource.PUBLISHED,
            resource__sites=[site],
        ).make()
        url = reverse("resources-bookmark-delete", args=[bookmark.resource_id])
        response = client.post(url)

    bookmark = models.Bookmark.deleted_on_site.get(id=bookmark.id)
    assert bookmark.deleted
    newurl = reverse("resources-resource-detail", args=[bookmark.resource_id])
    assertRedirects(response, newurl)


@pytest.mark.django_db
def test_user_cannot_delete_someone_else_bookmark(request, client):
    site = get_current_site(request)
    bookmark = Recipe(
        models.Bookmark,
        resource__status=models.Resource.PUBLISHED,
        resource__sites=[site],
        site=site,
    ).make()
    url = reverse("resources-bookmark-delete", args=[bookmark.resource_id])

    with login(client):
        response = client.post(url)

    bookmark = models.Bookmark.on_site.get(id=bookmark.id)
    assert not bookmark.deleted
    newurl = reverse("resources-resource-detail", args=[bookmark.resource_id])
    assertRedirects(response, newurl)


################################################################################
# Multisite
################################################################################


@pytest.mark.django_db
def test_search_resources_honors_multisite(request):
    other_site = Recipe(Site).make()
    current_site = get_current_site(request)
    my_resource = Recipe(models.Resource, sites=[current_site]).make()
    other_resource = Recipe(models.Resource, sites=[other_site]).make()
    result = models.Resource.search()
    assert my_resource in result
    assert other_resource not in result


@pytest.mark.django_db
def test_category_honors_multisite(request):
    other_site = Recipe(Site).make()
    current_site = get_current_site(request)
    my_category = Recipe(models.Category, sites=[current_site]).make()
    other_category = Recipe(models.Category, sites=[other_site]).make()
    result = models.Category.on_site.all()
    assert my_category in result
    assert other_category not in result


@pytest.mark.django_db
def test_bookmark_honors_multisite(request):
    other_site = Recipe(Site).make()
    current_site = get_current_site(request)
    my_bookmark = Recipe(models.Bookmark, site=current_site).make()
    other_bookmark = Recipe(models.Bookmark, site=other_site).make()
    result = models.Bookmark.on_site.all()
    assert my_bookmark in result
    assert other_bookmark not in result


@pytest.mark.django_db
def test_deleted_bookmark_honors_multisite(request):
    other_site = Recipe(Site).make()
    current_site = get_current_site(request)
    my_bookmark = Recipe(
        models.Bookmark, site=current_site, deleted="2022-03-10"
    ).make()
    other_bookmark = Recipe(
        models.Bookmark, site=other_site, deleted="2022-03-10"
    ).make()
    result = models.Bookmark.deleted_on_site.all()
    assert my_bookmark in result
    assert other_bookmark not in result


#
# Embedded resource view


@pytest.mark.django_db
def test_embedded_resource_detail_view_404_for_draft_resource(client, request):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.DRAFT,
    ).make()

    response = client.get(
        reverse("resources-resource-detail-embeded", args=[resource.id])
    )
    assert response.status_code == 404

    with login(client):
        response = client.get(
            reverse("resources-resource-detail-embeded", args=[resource.id])
        )
    assert response.status_code == 404


@pytest.mark.django_db
def test_embedded_resource_detail_view_returns_draft_to_resource_manager(
    client, request
):
    """Regression test: the "Pousse Reco" draft preview iframes the embed
    view for any user with manage_resources (see ResourceViewSet.get_queryset
    and resource_short_element.html). It must not blanket-404 on drafts."""
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.DRAFT,
    ).make()

    with login(client, groups=["example_com_staff"]):
        response = client.get(
            reverse("resources-resource-detail-embeded", args=[resource.id])
        )
    assert response.status_code == 200


@pytest.mark.django_db
def test_embedded_resource_detail_view_404_across_sites(client, request):
    other_site = Site.objects.create(domain="other2.example.com", name="other2")
    resource = Recipe(
        models.Resource,
        sites=[other_site],
        status=models.Resource.PUBLISHED,
    ).make()

    response = client.get(
        reverse("resources-resource-detail-embeded", args=[resource.id])
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_embedded_resource_detail_view_with_task_context(client, request):
    resource = Recipe(
        models.Resource,
        sites=[get_current_site(request)],
        status=models.Resource.PUBLISHED,
    ).make()

    task = Recipe(Task, resource=resource).make()

    response = client.get(
        path="{}?task_id={}".format(
            reverse("resources-resource-detail-embeded", args=[resource.id]),
            task.id,
        )
    )
    assert response.status_code == 200
    assert response.context["task"] == task
    assert response.context["contacts_to_display"] == []


@pytest.mark.django_db
def test_embedded_resource_detail_contacts_to_display(request, client):
    site = get_current_site(request)

    resource = Recipe(
        models.Resource,
        sites=[site],
        status=models.Resource.PUBLISHED,
    ).make()

    task = Recipe(Task, resource=resource).make()

    contact = baker.make(Contact)

    url = f"{reverse('resources-resource-detail-embeded', args=[resource.id])}?task_id={task.id}"

    with login(client) as user:
        response = client.get(url)
        assert response.status_code == 200
        assert response.context["contacts_to_display"] == []

        hitcount = baker.make(
            HitCount, site=site, content_object=contact, context_object=resource
        )
        baker.make(Hit, hitcount=hitcount, user=user)

        response = client.get(url)
        assert response.context["contacts_to_display"] == [contact.id]


@pytest.mark.django_db
def test_embedded_resource_detail_ds_prefill_button(request, client):
    site = get_current_site(request)
    resource = Recipe(
        models.Resource,
        sites=[site],
        status=models.Resource.PUBLISHED,
    ).make()
    Recipe(
        ds_models.DSResource,
        resource=resource,
        schema={"number": 42},
    ).make()
    task = Recipe(Task, resource=resource).make()

    url = f"{reverse('resources-resource-detail-embeded', args=[resource.id])}?task_id={task.id}"

    with login(client):
        response = client.get(url)
        assert response.context["resource"].has_dsresource
        assert reverse("projects-task-ds-prefill", args=(task.id,)) in str(
            response.content
        )


@pytest.mark.django_db
def test_staff_can_access_feed(client, current_site, staff_user):
    public_resources = baker.make(
        models.Resource,
        sites=[current_site],
        status=models.Resource.PUBLISHED,
        _fill_optional=["title"],
        _quantity=2,
    )
    draft_resource = baker.make(
        models.Resource,
        sites=[current_site],
        status=models.Resource.DRAFT,
        _fill_optional=["title"],
    )
    review_resource = baker.make(
        models.Resource,
        status=models.Resource.TO_REVIEW,
        sites=[current_site],
        _fill_optional=["title"],
    )

    client.force_login(staff_user)

    response = client.get(reverse("resources-feed"))

    assert response.status_code == 200
    for resource in public_resources:
        assert resource.title in response.text
    assert review_resource.title not in response.text
    assert draft_resource.title not in response.text


########################################################################
# non public resources
########################################################################


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name,with_id",
    [
        ("resources-resource-search", False),
        ("resources-resource-detail", True),
        ("resources-resource-detail-embeded", True),
    ],
)
def test_non_public_resources_redirect_anonymous_to_login(
    client, current_site, url_name, with_id
):
    baker.make(home_models.SiteConfiguration, site=current_site, public_resources=False)
    resource = baker.make(
        models.Resource, sites=[current_site], status=models.Resource.PUBLISHED
    )
    url = reverse(url_name, args=[resource.id] if with_id else [])

    response = client.get(url)

    assertRedirects(
        response,
        f"{reverse('account_login')}?next={url}",
        fetch_redirect_response=False,
    )


@pytest.mark.django_db
def test_non_public_resource_detail_available_for_logged_in_user(client, current_site):
    baker.make(home_models.SiteConfiguration, site=current_site, public_resources=False)
    resource = baker.make(
        models.Resource,
        sites=[current_site],
        status=models.Resource.PUBLISHED,
        title="A Nice title",
    )

    with login(client):
        response = client.get(reverse("resources-resource-detail", args=[resource.id]))

    assert response.status_code == 200
    assertContains(response, resource.title)


@pytest.mark.django_db
def test_non_public_resources_feed_not_found(client, current_site):
    baker.make(home_models.SiteConfiguration, site=current_site, public_resources=False)

    response = client.get(reverse("resources-feed"))

    assert response.status_code == 404


# eof


@pytest.mark.resource_update
@pytest.mark.django_db
def test_resource_update_page_does_not_preselect_foreign_unit(
    client, current_site, units_01
):
    fr_unit, be_unit = units_01
    resource = baker.make(
        models.Resource, sites=[current_site], admin_units_1=[be_unit]
    )

    with login(client, groups=["example_com_staff"]):
        response = client.get(reverse("resources-resource-update", args=[resource.id]))

    assert response.context["selected_departments"] == []


@pytest.mark.django_db
def test_resource_search_shortcut_ignores_advisor_foreign_units(
    client, current_site, units_01
):
    fr_unit, be_unit = units_01

    with login(client, groups=["example_com_advisor"]) as user:
        user.profile.admin_units_1.add(be_unit)
        response = client.get(reverse("resources-resource-search"))

    assert response.context["user_departments_codes"] == []
    assert response.context["limit_areas"] == []
