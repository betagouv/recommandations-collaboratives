"""
Project endpoints that bots reach with a service API key: listing and
retrieving projects, creating a project that skips moderation, and attaching
people to a project.

A bot lists and retrieves projects with the permission to list those of the
site. Only bots
may create projects and attach people, with a service API key and a permission
granted on the site: not staff, site admins (who hold every site permission)
or superusers.
"""

import pytest
from actstream.models import Action
from django.contrib.auth import models as auth_models
from django.contrib.sites.models import Site
from django.urls import reverse
from guardian.shortcuts import assign_perm
from model_bakery import baker
from notifications import models as notifications_models

from recoco import verbs
from recoco.apps.geomatics import models as geomatics_models

from .. import models


def project_data(**kwargs):
    return {
        "name": "a project",
        "description": "a description",
        "insee": "62000",
        "postcode": "62000",
        "owner_email": "owner@example.com",
        **kwargs,
    }


########################################################################
# list projects
########################################################################


@pytest.mark.django_db
def test_bot_with_list_permission_lists_projects_of_the_site(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.list_projects", service_account, current_site)

    response = bot_client.get(reverse("projects-list"))

    assert response.status_code == 200
    assert [p["id"] for p in response.data["results"]] == [project.id]


@pytest.mark.django_db
def test_bot_with_list_permission_on_another_site_cannot_list_projects(
    bot_client, service_account, project
):
    assign_perm("sites.list_projects", service_account, baker.make(Site))

    response = bot_client.get(reverse("projects-list"))

    assert response.status_code == 403


########################################################################
# retrieve a project
########################################################################


@pytest.mark.django_db
def test_bot_with_list_permission_retrieves_a_project_of_the_site(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.list_projects", service_account, current_site)

    response = bot_client.get(reverse("projects-detail", args=[project.id]))

    assert response.status_code == 200
    assert response.data["id"] == project.id


@pytest.mark.django_db
def test_bot_without_permission_cannot_retrieve_a_project(bot_client, project):
    response = bot_client.get(reverse("projects-detail", args=[project.id]))

    assert response.status_code == 403


@pytest.mark.django_db
def test_bot_with_list_permission_on_another_site_cannot_retrieve_a_project(
    bot_client, service_account, project
):
    assign_perm("sites.list_projects", service_account, baker.make(Site))

    response = bot_client.get(reverse("projects-detail", args=[project.id]))

    assert response.status_code == 403


########################################################################
# create project: who may
########################################################################


@pytest.mark.django_db
def test_bot_with_permission_on_another_site_cannot_create_project(
    bot_client, service_account
):
    assign_perm("sites.create_projects", service_account, baker.make(Site))

    response = bot_client.post(reverse("projects-list"), data=project_data())

    assert response.status_code == 403
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_site_admin_cannot_create_project(api_client, admin_user):
    api_client.force_authenticate(admin_user)

    response = api_client.post(reverse("projects-list"), data=project_data())

    assert response.status_code == 403
    assert not models.Project.objects.exists()


########################################################################
# create project: what it does
########################################################################


@pytest.mark.django_db
def test_bot_creates_a_validated_project(bot_client, service_account, current_site):
    assign_perm("sites.create_projects", service_account, current_site)
    commune = baker.make(geomatics_models.Commune, insee="62000", postal="62000")
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"),
        data=project_data(location="somewhere", owner_email="OWNER@example.com"),
    )

    assert response.status_code == 201

    project = models.Project.objects.get(pk=response.data["id"])
    assert project.name == "a project"
    assert project.description == "a description"
    assert project.commune == commune
    assert project.submitted_by == owner
    assert project.owner == owner

    project_site = project.project_sites.get(site=current_site)
    assert project_site.status == "TO_PROCESS"
    assert project_site.is_origin is True

    # the history is kept, but no one is notified
    assert Action.objects.filter(
        actor_object_id=str(service_account.pk), verb=verbs.Project.VALIDATED_BY
    ).exists()
    assert Action.objects.filter(
        actor_object_id=str(owner.pk), verb=verbs.Project.JOINED_OWNER
    ).exists()
    assert not notifications_models.Notification.objects.exists()


@pytest.mark.django_db
def test_project_status_can_be_given(bot_client, service_account, current_site):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(geomatics_models.Commune, insee="62000", postal="62000")
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(status="IN_PROGRESS")
    )

    assert response.status_code == 201
    assert response.data["status"] == "IN_PROGRESS"
    project = models.Project.objects.get(pk=response.data["id"])
    assert project.project_sites.get(site=current_site).status == "IN_PROGRESS"


@pytest.mark.django_db
def test_coordinates_can_be_given(bot_client, service_account, current_site):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(geomatics_models.Commune, insee="62000", postal="62000")
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(latitude=50.5, longitude=2.5)
    )

    assert response.status_code == 201
    project = models.Project.objects.get(pk=response.data["id"])
    assert project.location_y == 50.5
    assert project.location_x == 2.5


@pytest.mark.django_db
def test_latitude_without_longitude_is_rejected(
    bot_client, service_account, current_site
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(geomatics_models.Commune, insee="62000", postal="62000")
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(latitude=50.5)
    )

    assert response.status_code == 400
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_postcode_of_another_commune_is_rejected(
    bot_client, service_account, current_site
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(geomatics_models.Commune, insee="62000", postal="62000")
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(postcode="59000")
    )

    assert response.status_code == 400
    assert "insee" in response.data
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_draft_status_is_rejected(bot_client, service_account, current_site):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(geomatics_models.Commune, insee="62000", postal="62000")

    response = bot_client.post(
        reverse("projects-list"), data=project_data(status="DRAFT")
    )

    assert response.status_code == 400
    assert "status" in response.data
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_unknown_insee_code_is_rejected(bot_client, service_account, current_site):
    assign_perm("sites.create_projects", service_account, current_site)
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(insee="00000")
    )

    assert response.status_code == 400
    assert "insee" in response.data
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_unknown_owner_email_is_rejected(bot_client, service_account, current_site):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(geomatics_models.Commune, insee="62000", postal="62000")

    response = bot_client.post(reverse("projects-list"), data=project_data())

    assert response.status_code == 400
    assert "owner_email" in response.data
    assert not models.Project.objects.exists()
    assert not auth_models.User.objects.filter(email="owner@example.com").exists()


########################################################################
# attach people to a project: who may
########################################################################


@pytest.mark.django_db
def test_bot_with_permission_on_another_site_cannot_attach_member(
    bot_client, service_account, project
):
    assign_perm(
        "sites.manage_project_members_advisors", service_account, baker.make(Site)
    )

    response = bot_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "jane@example.com", "role": "COLLABORATOR"},
    )

    assert response.status_code == 403
    assert not models.ProjectMember.objects.exists()


@pytest.mark.django_db
def test_site_admin_cannot_attach_member(api_client, admin_user, project):
    api_client.force_authenticate(admin_user)

    response = api_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "jane@example.com", "role": "COLLABORATOR"},
    )

    assert response.status_code == 403
    assert not models.ProjectMember.objects.exists()


@pytest.mark.django_db
def test_project_of_another_site_is_not_found(
    bot_client, service_account, current_site, make_project
):
    assign_perm("sites.manage_project_members_advisors", service_account, current_site)
    project = make_project(site=baker.make(Site))

    response = bot_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "jane@example.com", "role": "COLLABORATOR"},
    )

    assert response.status_code == 404
    assert not models.ProjectMember.objects.exists()


########################################################################
# attach people to a project: what it does
########################################################################


@pytest.mark.django_db
def test_bot_attaches_a_collaborator(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.manage_project_members_advisors", service_account, current_site)
    jane = baker.make(auth_models.User, email="jane@example.com")
    jane.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "JANE@example.com", "role": "COLLABORATOR"},
    )

    # the email is matched whatever its case
    assert response.status_code == 201
    assert response.data["email"] == "JANE@example.com"

    membership = models.ProjectMember.objects.get(project=project, member=jane)
    assert membership.is_owner is False

    # the history is kept, but no one is notified
    assert Action.objects.filter(
        actor_object_id=str(jane.pk), verb=verbs.Project.JOINED_BY_INVITATION
    ).exists()
    assert not notifications_models.Notification.objects.exists()


@pytest.mark.django_db
def test_bot_attaches_an_advisor(
    bot_client, service_account, current_site, project, staff_user
):
    assign_perm("sites.manage_project_members_advisors", service_account, current_site)
    staff_user.email = "john@example.com"
    staff_user.save()

    response = bot_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "john@example.com", "role": "SWITCHTENDER"},
    )

    assert response.status_code == 201

    switchtending = models.ProjectSwitchtender.objects.get(
        project=project, switchtender=staff_user, site=current_site
    )
    assert switchtending.is_observer is False
    assert Action.objects.filter(
        actor_object_id=str(staff_user.pk), verb=verbs.Project.BECAME_ADVISOR
    ).exists()
    assert not notifications_models.Notification.objects.exists()


@pytest.mark.django_db
def test_observer_role_is_rejected(
    bot_client, service_account, current_site, project, staff_user
):
    assign_perm("sites.manage_project_members_advisors", service_account, current_site)
    staff_user.email = "john@example.com"
    staff_user.save()

    response = bot_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "john@example.com", "role": "OBSERVER"},
    )

    # the observer role is bound to disappear
    assert response.status_code == 400
    assert "role" in response.data
    assert not models.ProjectSwitchtender.objects.filter(project=project).exists()


@pytest.mark.django_db
def test_attaching_again_writes_no_new_history(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.manage_project_members_advisors", service_account, current_site)
    jane = baker.make(auth_models.User, email="jane@example.com")
    jane.profile.sites.add(current_site)
    url = reverse("projects-members-advisors-create", args=[project.id])
    data = {"email": "jane@example.com", "role": "COLLABORATOR"}

    first_response = bot_client.post(url, data=data)
    second_response = bot_client.post(url, data=data)

    assert first_response.status_code == 201
    # the person already holds the role, nothing is created
    assert second_response.status_code == 200
    assert models.ProjectMember.objects.filter(project=project).count() == 1
    assert Action.objects.filter(verb=verbs.Project.JOINED_BY_INVITATION).count() == 1


@pytest.mark.django_db
def test_unknown_member_email_is_rejected(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.manage_project_members_advisors", service_account, current_site)

    response = bot_client.post(
        reverse("projects-members-advisors-create", args=[project.id]),
        data={"email": "jane@example.com", "role": "COLLABORATOR"},
    )

    assert response.status_code == 400
    assert "email" in response.data
    assert not models.ProjectMember.objects.exists()
    assert not auth_models.User.objects.filter(email="jane@example.com").exists()
