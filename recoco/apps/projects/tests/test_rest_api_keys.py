"""
Project endpoints that bots reach with a service API key: listing, retrieving and deleting projects,
creating a project that skips moderation, and managing the participants of a
project: listing and attaching them, updating their roles or making one of them
the owner (PATCH), and removing them.

A bot lists and retrieves projects with the permission to list those of the
site. Only bots
may create projects and manage their participants, with a service API key and a permission
granted on the site: not staff, site admins (who hold every site permission)
or superusers.
"""

import uuid

import pytest
from actstream.models import Action
from django.contrib.auth import models as auth_models
from django.contrib.sites.models import Site
from django.urls import reverse
from guardian.shortcuts import assign_perm
from model_bakery import baker
from notifications import models as notifications_models
from notifications.signals import notify

from recoco import verbs
from recoco.apps.geomatics import models as geomatics_models

from .. import models, utils


@pytest.fixture
def bot_client(bot_client):
    """The bot client of conftest, sending JSON by default"""
    bot_client.default_format = "json"
    return bot_client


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
# change a project: who may
########################################################################


def change_project_url(project):
    return reverse("projects-detail", args=[project.id])


@pytest.fixture
def changer_client(bot_client, service_account, current_site):
    """A bot client allowed to change the projects of the site"""
    assign_perm("sites.change_projects", service_account, current_site)
    return bot_client


@pytest.mark.django_db
def test_anonymous_cannot_change_project(api_client, project):
    name = project.name

    response = api_client.patch(
        change_project_url(project), data={"name": "new name"}, format="json"
    )

    assert response.status_code in (401, 403)
    project.refresh_from_db()
    assert project.name == name


@pytest.mark.django_db
def test_bot_without_permission_cannot_change_project(bot_client, project):
    name = project.name

    response = bot_client.patch(change_project_url(project), data={"name": "new name"})

    assert response.status_code == 403
    project.refresh_from_db()
    assert project.name == name


@pytest.mark.django_db
def test_bot_with_permission_on_another_site_cannot_change_project(
    bot_client, service_account, project
):
    assign_perm("sites.change_projects", service_account, baker.make(Site))
    name = project.name

    response = bot_client.patch(change_project_url(project), data={"name": "new name"})

    assert response.status_code == 403
    project.refresh_from_db()
    assert project.name == name


########################################################################
# change a project: what it does
########################################################################


@pytest.mark.django_db
def test_bot_changes_a_project(changer_client, project):
    response = changer_client.patch(
        change_project_url(project),
        data={"name": "new name", "description": "new description"},
    )

    assert response.status_code == 200
    assert response.data["name"] == "new name"

    # the name is only written by the full project serializer
    project.refresh_from_db()
    assert project.name == "new name"
    assert project.description == "new description"


@pytest.mark.django_db
def test_bot_cannot_change_read_only_fields(changer_client, project):
    muted = project.muted

    response = changer_client.patch(
        change_project_url(project), data={"muted": not muted}
    )

    assert response.status_code == 200
    project.refresh_from_db()
    assert project.muted == muted


@pytest.mark.django_db
def test_invalid_project_data_is_rejected(changer_client, project):
    name = project.name

    response = changer_client.patch(change_project_url(project), data={"name": ""})

    assert response.status_code == 400
    assert "name" in response.data
    project.refresh_from_db()
    assert project.name == name


@pytest.mark.django_db
def test_project_of_another_site_is_not_changed(changer_client, make_project):
    project = make_project(site=baker.make(Site))
    name = project.name

    response = changer_client.patch(
        change_project_url(project), data={"name": "new name"}
    )

    assert response.status_code == 404
    project.refresh_from_db()
    assert project.name == name


@pytest.mark.django_db
def test_deleted_project_is_not_changed(changer_client, project):
    utils.delete_project(project)
    name = project.name

    response = changer_client.patch(
        change_project_url(project), data={"name": "new name"}
    )

    assert response.status_code == 404
    project.refresh_from_db()
    assert project.name == name


@pytest.mark.django_db
def test_collaborator_only_changes_the_location(api_client, current_site, project):
    # people keep their own permissions, the one of bots does not apply to them
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)
    utils.assign_collaborator(owner, project, is_owner=True)
    name = project.name
    api_client.force_authenticate(owner)

    response = api_client.patch(
        change_project_url(project),
        data={"name": "new name", "location": "somewhere"},
        format="json",
    )

    assert response.status_code == 200
    project.refresh_from_db()
    assert project.location == "somewhere"
    assert project.name == name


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
def test_bot_creates_a_validated_project(
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    commune = baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )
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
def test_project_status_can_be_given(
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )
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
def test_coordinates_can_be_given(
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )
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
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(latitude=50.5)
    )

    assert response.status_code == 400
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_postcode_of_another_commune_is_rejected(
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )
    owner = baker.make(auth_models.User, email="owner@example.com")
    owner.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-list"), data=project_data(postcode="59000")
    )

    assert response.status_code == 400
    assert "insee" in response.data
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_draft_status_is_rejected(
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )

    response = bot_client.post(
        reverse("projects-list"), data=project_data(status="DRAFT")
    )

    assert response.status_code == 400
    assert "status" in response.data
    assert not models.Project.objects.exists()


@pytest.mark.django_db
def test_unknown_insee_code_is_rejected(
    bot_client, service_account, current_site, site_country
):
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
def test_unknown_owner_email_is_rejected(
    bot_client, service_account, current_site, site_country
):
    assign_perm("sites.create_projects", service_account, current_site)
    baker.make(
        geomatics_models.Commune,
        insee="62000",
        postal="62000",
        admin_unit_1__admin_unit_0__country=site_country,
    )

    response = bot_client.post(reverse("projects-list"), data=project_data())

    assert response.status_code == 400
    assert "owner_email" in response.data
    assert not models.Project.objects.exists()
    assert not auth_models.User.objects.filter(email="owner@example.com").exists()


########################################################################
# attach people to a project: who may
########################################################################


@pytest.mark.django_db
def test_bot_with_permission_on_another_site_cannot_attach_participant(
    bot_client, service_account, project
):
    assign_perm("sites.manage_project_participants", service_account, baker.make(Site))

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "jane@example.com", "roles": ["COLLABORATOR"]},
    )

    assert response.status_code == 403
    assert not models.ProjectMember.objects.exists()


@pytest.mark.django_db
def test_site_admin_cannot_attach_participant(api_client, admin_user, project):
    api_client.force_authenticate(admin_user)

    response = api_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "jane@example.com", "roles": ["COLLABORATOR"]},
    )

    assert response.status_code == 403
    assert not models.ProjectMember.objects.exists()


@pytest.mark.django_db
def test_project_of_another_site_is_not_found(
    bot_client, service_account, current_site, make_project
):
    assign_perm("sites.manage_project_participants", service_account, current_site)
    project = make_project(site=baker.make(Site))

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "jane@example.com", "roles": ["COLLABORATOR"]},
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
    assign_perm("sites.manage_project_participants", service_account, current_site)
    jane = baker.make(auth_models.User, email="jane@example.com")
    jane.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "JANE@example.com", "roles": ["COLLABORATOR"]},
    )

    # the email is matched whatever its case
    assert response.status_code == 201
    assert response.data == {
        "email": "JANE@example.com",
        "roles": ["COLLABORATOR"],
        "is_owner": False,
    }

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
    assign_perm("sites.manage_project_participants", service_account, current_site)
    staff_user.email = "john@example.com"
    staff_user.save()

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "john@example.com", "roles": ["ADVISOR"]},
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
@pytest.mark.parametrize(
    "data",
    [
        {"roles": ["OBSERVER"]},
        {"roles": ["ADVISOR", "OBSERVER"]},
        {"roles": []},
    ],
)
def test_invalid_roles_are_rejected(
    bot_client, service_account, current_site, project, staff_user, data
):
    assign_perm("sites.manage_project_participants", service_account, current_site)
    staff_user.email = "john@example.com"
    staff_user.save()

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "john@example.com", **data},
    )

    assert response.status_code == 400
    assert "roles" in response.data
    assert not models.ProjectSwitchtender.objects.filter(project=project).exists()


@pytest.mark.django_db
def test_bot_attaches_someone_with_both_roles(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.manage_project_participants", service_account, current_site)
    jane = baker.make(auth_models.User, email="jane@example.com")
    jane.profile.sites.add(current_site)

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "jane@example.com", "roles": ["ADVISOR", "COLLABORATOR"]},
    )

    assert response.status_code == 201
    assert response.data["roles"] == ["COLLABORATOR", "ADVISOR"]
    assert utils.get_roles(jane, project, current_site) == [
        "COLLABORATOR",
        "ADVISOR",
    ]
    assert Action.objects.filter(verb=verbs.Project.JOINED_BY_INVITATION).count() == 1
    assert Action.objects.filter(verb=verbs.Project.BECAME_ADVISOR).count() == 1
    assert not notifications_models.Notification.objects.exists()


@pytest.mark.django_db
def test_attaching_again_writes_no_new_history(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.manage_project_participants", service_account, current_site)
    jane = baker.make(auth_models.User, email="jane@example.com")
    jane.profile.sites.add(current_site)
    url = reverse("projects-participants-list", args=[project.id])
    data = {"email": "jane@example.com", "roles": ["COLLABORATOR"]}

    first_response = bot_client.post(
        url,
        data=data,
    )
    second_response = bot_client.post(
        url,
        data=data,
    )

    assert first_response.status_code == 201
    # the person already holds the role, nothing is created
    assert second_response.status_code == 200
    assert models.ProjectMember.objects.filter(project=project).count() == 1
    assert Action.objects.filter(verb=verbs.Project.JOINED_BY_INVITATION).count() == 1

    # a new role is added, the one already held is kept
    third_response = bot_client.post(
        url,
        data={"email": "jane@example.com", "roles": ["ADVISOR"]},
    )

    assert third_response.status_code == 201
    assert third_response.data["roles"] == ["COLLABORATOR", "ADVISOR"]
    assert Action.objects.filter(verb=verbs.Project.JOINED_BY_INVITATION).count() == 1


@pytest.mark.django_db
def test_unknown_participant_email_is_rejected(
    bot_client, service_account, current_site, project
):
    assign_perm("sites.manage_project_participants", service_account, current_site)

    response = bot_client.post(
        reverse("projects-participants-list", args=[project.id]),
        data={"email": "jane@example.com", "roles": ["COLLABORATOR"]},
    )

    assert response.status_code == 400
    assert "email" in response.data
    assert not models.ProjectMember.objects.exists()
    assert not auth_models.User.objects.filter(email="jane@example.com").exists()


########################################################################
# list the participants of a project, update or remove them: who may
########################################################################


def detail_url(project, email):
    return reverse("projects-participants-detail", args=[project.id, email])


@pytest.fixture
def make_participant(current_site):
    """Return a factory attaching someone to a project with the given role"""

    def _make_participant(project, role="COLLABORATOR", email=None, is_owner=False):
        email = email or f"{uuid.uuid4().hex}@example.com"
        user = baker.make(auth_models.User, username=email, email=email)
        user.profile.sites.add(current_site)

        if is_owner:
            utils.assign_collaborator(user, project, is_owner=True)
        else:
            utils.assign_role(user, project, role, current_site)

        return user

    return _make_participant


@pytest.fixture
def manager_client(bot_client, service_account, current_site):
    """A bot client allowed to manage the participants of the projects of the site"""
    assign_perm("sites.manage_project_participants", service_account, current_site)
    return bot_client


# for each endpoint: how to call it on a project, for the given collaborator
# TODO give readable var names
PARTICIPANT_CALLS = {
    "list": lambda client, project, user: client.get(
        reverse("projects-participants-list", args=[project.id])
    ),
    "remove_participant": lambda client, project, user: client.delete(
        detail_url(project, user.username)
    ),
    "update_roles": lambda client, project, user: client.patch(
        detail_url(project, user.username),
        data={"roles": ["ADVISOR"]},
    ),
    "change_owner": lambda client, project, user: client.patch(
        detail_url(project, user.username),
        data={"is_owner": True},
    ),
}


def assert_participants_unchanged(project, owner, collaborator):
    assert project.owner == owner
    assert models.ProjectMember.objects.filter(
        project=project, member=collaborator
    ).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("call", PARTICIPANT_CALLS.keys())
def test_anonymous_cannot_manage_participants(
    api_client, project, make_participant, call
):
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)

    response = PARTICIPANT_CALLS[call](api_client, project, collaborator)

    assert response.status_code in (401, 403)
    assert_participants_unchanged(project, owner, collaborator)


@pytest.mark.django_db
@pytest.mark.parametrize("call", PARTICIPANT_CALLS.keys())
def test_bot_without_permission_cannot_manage_participants(
    bot_client, project, make_participant, call
):
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)

    response = PARTICIPANT_CALLS[call](bot_client, project, collaborator)

    assert response.status_code == 403
    assert_participants_unchanged(project, owner, collaborator)


@pytest.mark.django_db
@pytest.mark.parametrize("call", PARTICIPANT_CALLS.keys())
def test_bot_with_permission_on_another_site_cannot_manage_participants(
    bot_client, service_account, project, make_participant, call
):
    assign_perm("sites.manage_project_participants", service_account, baker.make(Site))
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)

    response = PARTICIPANT_CALLS[call](bot_client, project, collaborator)

    assert response.status_code == 403
    assert_participants_unchanged(project, owner, collaborator)


@pytest.mark.django_db
@pytest.mark.parametrize("call", PARTICIPANT_CALLS.keys())
@pytest.mark.parametrize("username", ["staff_user", "admin_user"])
def test_staff_and_admin_cannot_manage_participants(
    request, api_client, project, make_participant, call, username
):
    api_client.force_authenticate(request.getfixturevalue(username))
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)

    response = PARTICIPANT_CALLS[call](api_client, project, collaborator)

    assert response.status_code == 403
    assert_participants_unchanged(project, owner, collaborator)


@pytest.mark.django_db
@pytest.mark.parametrize("call", PARTICIPANT_CALLS.keys())
def test_superuser_cannot_manage_participants(
    api_client, project, make_participant, call
):
    api_client.force_authenticate(baker.make(auth_models.User, is_superuser=True))
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)

    response = PARTICIPANT_CALLS[call](api_client, project, collaborator)

    assert response.status_code == 403
    assert_participants_unchanged(project, owner, collaborator)


@pytest.mark.django_db
@pytest.mark.parametrize("call", PARTICIPANT_CALLS.keys())
def test_participants_of_a_project_of_another_site_are_not_found(
    manager_client, make_project, make_participant, call
):
    project = make_project()
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)
    # the project lives on another site once its participants are attached
    project.project_sites.update(site=baker.make(Site))

    response = PARTICIPANT_CALLS[call](manager_client, project, collaborator)

    assert response.status_code == 404
    assert_participants_unchanged(project, owner, collaborator)


########################################################################
# list the participants of a project, and remove them or their roles
########################################################################


@pytest.mark.django_db
def test_bot_lists_the_participants(
    current_site, manager_client, project, make_participant
):
    owner = make_participant(project, email="owner@example.com", is_owner=True)
    collaborator = make_participant(project, email="jane@example.com")
    advisor = make_participant(project, "ADVISOR", email="john@example.com")

    # someone holding two roles is listed once
    utils.assign_role(collaborator, project, "ADVISOR", current_site)

    # an advisor on another site is not listed
    other_site = baker.make(Site)
    utils.assign_advisor(baker.make(auth_models.User), project, site=other_site)

    response = manager_client.get(
        reverse("projects-participants-list", args=[project.id])
    )

    assert response.status_code == 200
    assert response.data[0] == {
        "email": owner.email,
        "roles": ["COLLABORATOR"],
        "is_owner": True,
    }
    assert [
        (participation["email"], participation["roles"], participation["is_owner"])
        for participation in response.data
    ] == [
        (owner.email, ["COLLABORATOR"], True),
        (collaborator.email, ["COLLABORATOR", "ADVISOR"], False),
        (advisor.email, ["ADVISOR"], False),
    ]


@pytest.mark.django_db
def test_bot_removes_the_collaborator_role(
    manager_client, current_site, project, make_participant
):
    collaborator = make_participant(project, email="jane@example.com")
    utils.assign_role(collaborator, project, "ADVISOR", current_site)

    # the email of the url is case insensitive
    response = manager_client.patch(
        detail_url(project, "JANE@example.com"),
        data={"roles": ["ADVISOR"]},
    )

    assert response.status_code == 200
    assert response.data == {
        "email": "jane@example.com",
        "roles": ["ADVISOR"],
        "is_owner": False,
    }

    assert utils.get_roles(collaborator, project, current_site) == ["ADVISOR"]
    # a permission shared by both roles is kept
    assert collaborator.has_perm("projects.manage_collaborators", project)


@pytest.mark.django_db
def test_bot_adds_a_role(manager_client, current_site, project, make_participant):
    advisor = make_participant(project, "ADVISOR")

    response = manager_client.patch(
        detail_url(project, advisor.username),
        data={"roles": ["ADVISOR", "COLLABORATOR"]},
    )

    assert response.status_code == 200
    assert utils.get_roles(advisor, project, current_site) == [
        "COLLABORATOR",
        "ADVISOR",
    ]
    # the history is kept, but no one is notified
    assert Action.objects.filter(
        actor_object_id=str(advisor.pk), verb=verbs.Project.JOINED_BY_INVITATION
    ).exists()
    assert not notifications_models.Notification.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("roles", [["OBSERVER"], ["UNKNOWN"], "ADVISOR"])
def test_unknown_role_is_rejected(
    manager_client, current_site, project, make_participant, roles
):
    advisor = make_participant(project, "ADVISOR")

    response = manager_client.patch(
        detail_url(project, advisor.username),
        data={"roles": roles},
    )

    assert response.status_code == 400
    assert "roles" in response.data
    assert utils.get_roles(advisor, project, current_site) == ["ADVISOR"]


@pytest.mark.django_db
def test_non_participant_is_not_found(current_site, manager_client, project):
    jane = baker.make(auth_models.User, username="jane@example.com")
    jane.profile.sites.add(current_site)

    response = manager_client.patch(
        detail_url(project, jane.username),
        data={"roles": ["COLLABORATOR"]},
    )

    assert response.status_code == 404
    assert not models.ProjectMember.objects.filter(project=project).exists()


@pytest.mark.django_db
def test_empty_roles_removes_the_participant(
    manager_client, current_site, project, make_participant
):
    collaborator = make_participant(project)
    utils.assign_role(collaborator, project, "ADVISOR", current_site)

    response = manager_client.patch(
        detail_url(project, collaborator.username),
        data={"roles": []},
    )

    assert response.status_code == 204
    assert utils.get_roles(collaborator, project, current_site) == []
    assert not collaborator.has_perm("projects.view_project", project)


@pytest.mark.django_db
def test_put_is_not_allowed(manager_client, current_site, project, make_participant):
    collaborator = make_participant(project)

    response = manager_client.put(
        detail_url(project, collaborator.username),
        data={"roles": ["ADVISOR"], "is_owner": False},
    )

    assert response.status_code == 405
    assert utils.get_roles(collaborator, project, current_site) == ["COLLABORATOR"]


@pytest.mark.django_db
def test_bot_removes_a_participant(
    manager_client, current_site, project, make_participant
):
    owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)

    # to check they are cleaned up when the participant is removed
    notify.send(sender=owner, recipient=collaborator, verb="a verb", target=project)
    baker.make(
        models.UserProjectStatus, site=current_site, user=collaborator, project=project
    )

    url = reverse(
        "projects-participants-detail", args=[project.id, collaborator.username]
    )
    response = manager_client.delete(url)

    assert response.status_code == 204

    assert not models.ProjectMember.objects.filter(
        project=project, member=collaborator
    ).exists()
    assert not models.ProjectSwitchtender.objects.filter(
        project=project, switchtender=collaborator
    ).exists()
    assert not collaborator.has_perm("projects.view_project", project)
    assert not notifications_models.Notification.objects.filter(
        recipient=collaborator
    ).exists()
    assert not models.UserProjectStatus.objects.filter(
        user=collaborator, project=project
    ).exists()

    # the other collaborators are kept
    assert models.ProjectMember.objects.filter(project=project, member=owner).exists()


@pytest.mark.django_db
def test_unknown_participant_is_rejected(manager_client, project, make_participant):
    make_participant(project)
    make_participant(project, "ADVISOR")

    # no account answers a 400, an account that is not a participant a 404
    assert (
        manager_client.delete(detail_url(project, "unknown@example.com")).status_code
        == 400
    )

    # nobody else is removed instead
    assert models.ProjectMember.objects.filter(project=project).count() == 1
    assert models.ProjectSwitchtender.objects.filter(project=project).count() == 1


@pytest.mark.django_db
def test_owner_is_not_removed(manager_client, current_site, project, make_participant):
    owner = make_participant(project, is_owner=True)
    utils.assign_role(owner, project, "ADVISOR", current_site)

    url = detail_url(project, owner.username)
    assert manager_client.delete(url).status_code == 400

    # the owner cannot stop being a collaborator, nor the owner
    for data in ({"roles": ["ADVISOR"]}, {"roles": []}, {"is_owner": False}):
        assert (
            manager_client.patch(
                url,
                data=data,
            ).status_code
            == 400
        )

    assert project.owner == owner
    assert utils.get_roles(owner, project, current_site) == [
        "COLLABORATOR",
        "ADVISOR",
    ]

    # yet the owner can stop being an advisor
    response = manager_client.patch(
        url,
        data={"roles": ["COLLABORATOR"]},
    )
    assert response.status_code == 200
    assert response.data["is_owner"] is True

    assert utils.get_roles(owner, project, current_site) == ["COLLABORATOR"]
    assert owner.has_perm("projects.use_tasks", project)


########################################################################
# change the owner of a project
########################################################################


@pytest.mark.django_db
def test_bot_changes_the_owner(manager_client, project, make_participant):
    former_owner = make_participant(project, is_owner=True)
    collaborator = make_participant(project)
    make_participant(project, "ADVISOR")

    collaborator.profile.phone_no = "0102030405"
    collaborator.profile.save()

    # the email of the url is case insensitive
    response = manager_client.patch(
        detail_url(project, collaborator.username.upper()),
        data={"is_owner": True},
    )

    assert response.status_code == 200
    assert response.data == {
        "email": collaborator.email,
        "roles": ["COLLABORATOR"],
        "is_owner": True,
    }

    assert project.owner == collaborator

    # the former owner remains a collaborator
    assert models.ProjectMember.objects.filter(
        project=project, member=former_owner, is_owner=False
    ).exists()

    project.refresh_from_db()
    # the phone number is stored normalized
    assert project.phone == "+33102030405"

    # the history is kept, but no one is notified
    assert Action.objects.filter(
        actor_object_id=str(collaborator.pk), verb=verbs.Project.NEW_OWNER
    ).exists()
    assert not notifications_models.Notification.objects.exists()


@pytest.mark.django_db
def test_advisor_made_owner_becomes_a_collaborator(
    manager_client, current_site, project, make_participant
):
    make_participant(project, is_owner=True)
    advisor = make_participant(project, "ADVISOR")

    response = manager_client.patch(
        detail_url(project, advisor.username),
        data={"is_owner": True},
    )

    assert response.status_code == 200
    assert project.owner == advisor
    assert utils.get_roles(advisor, project, current_site) == [
        "COLLABORATOR",
        "ADVISOR",
    ]


@pytest.mark.django_db
def test_unknown_email_is_rejected_as_new_owner(
    manager_client, project, make_participant
):
    owner = make_participant(project, is_owner=True)

    response = manager_client.patch(
        detail_url(project, "jane@example.com"),
        data={"is_owner": True},
    )

    # no account is ever created
    assert response.status_code == 400
    assert project.owner == owner
    assert not auth_models.User.objects.filter(email="jane@example.com").exists()


@pytest.mark.django_db
def test_owner_account_of_another_site_is_rejected_as_new_owner(
    current_site, manager_client, project, make_participant
):
    owner = make_participant(project, is_owner=True)
    jane = baker.make(auth_models.User, username="jane@example.com")
    jane.profile.sites.add(baker.make(Site))

    response = manager_client.patch(
        detail_url(project, "jane@example.com"),
        data={"is_owner": True},
    )

    assert response.status_code == 400
    assert project.owner == owner
    assert current_site not in jane.profile.sites.all()


@pytest.mark.django_db
def test_current_owner_is_a_noop(manager_client, project, make_participant):
    owner = make_participant(project, is_owner=True)
    make_participant(project)

    response = manager_client.patch(
        detail_url(project, owner.username),
        data={"is_owner": True},
    )

    assert response.status_code == 200
    assert project.owner == owner
    assert not Action.objects.filter(verb=verbs.Project.NEW_OWNER).exists()
    assert models.ProjectMember.objects.filter(project=project).count() == 2
    assert not notifications_models.Notification.objects.exists()


########################################################################
# delete a project
########################################################################


def delete_project_url(project):
    return reverse("projects-detail", args=[project.id])


@pytest.fixture
def deleter_client(bot_client, service_account, current_site):
    """A bot client allowed to delete the projects of the site"""
    assign_perm("sites.delete_projects", service_account, current_site)
    return bot_client


@pytest.mark.django_db
def test_anonymous_cannot_delete_project(api_client, project):
    response = api_client.delete(delete_project_url(project))

    assert response.status_code in (401, 403)
    project.refresh_from_db()
    assert project.deleted is None


@pytest.mark.django_db
def test_bot_without_permission_cannot_delete_project(bot_client, project):
    response = bot_client.delete(delete_project_url(project))

    assert response.status_code == 403
    project.refresh_from_db()
    assert project.deleted is None


@pytest.mark.django_db
def test_bot_with_permission_on_another_site_cannot_delete_project(
    bot_client, service_account, project
):
    assign_perm("sites.delete_projects", service_account, baker.make(Site))

    response = bot_client.delete(delete_project_url(project))

    assert response.status_code == 403
    project.refresh_from_db()
    assert project.deleted is None


@pytest.mark.django_db
@pytest.mark.parametrize("username", ["staff_user", "admin_user"])
def test_staff_and_admin_cannot_delete_project(request, api_client, project, username):
    # staff hold `delete_projects` on the site, but delete from the site instead
    api_client.force_authenticate(request.getfixturevalue(username))

    response = api_client.delete(delete_project_url(project))

    assert response.status_code == 403
    project.refresh_from_db()
    assert project.deleted is None


@pytest.mark.django_db
def test_superuser_cannot_delete_project(api_client, project):
    api_client.force_authenticate(baker.make(auth_models.User, is_superuser=True))

    response = api_client.delete(delete_project_url(project))

    assert response.status_code == 403
    project.refresh_from_db()
    assert project.deleted is None


@pytest.mark.django_db
def test_bot_deletes_a_project(deleter_client, project):
    response = deleter_client.delete(delete_project_url(project))

    assert response.status_code == 204
    project.refresh_from_db()
    assert project.deleted is not None
    assert project.updated_on == project.deleted
    # a soft delete: nothing is removed from the database
    assert models.Project.objects_deleted.filter(pk=project.pk).exists()


@pytest.mark.django_db
def test_already_deleted_project_is_not_found(deleter_client, project):
    utils.delete_project(project)
    deleted_on = project.deleted

    response = deleter_client.delete(delete_project_url(project))

    assert response.status_code == 404
    project.refresh_from_db()
    assert project.deleted == deleted_on


@pytest.mark.django_db
def test_project_of_another_site_is_not_deleted(deleter_client, make_project):
    project = make_project(site=baker.make(Site))

    response = deleter_client.delete(delete_project_url(project))

    assert response.status_code == 404
    project.refresh_from_db()
    assert project.deleted is None
