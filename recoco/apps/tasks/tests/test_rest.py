# encoding: utf-8

"""
kTests for project application

authors: raphael.marvie@beta.gouv.fr, guillaume.libersat@beta.gouv.fr
created: 2021-06-01 10:11:56 CEST
"""

import pytest
from django.contrib.auth import models as auth_models
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm
from model_bakery import baker
from notifications.signals import notify
from rest_framework.test import APIClient

from recoco import verbs
from recoco.apps.addressbook.models import Contact
from recoco.apps.conversations.models import Message
from recoco.apps.demarches_simplifiees.models import DSResource
from recoco.apps.projects import models as project_models
from recoco.apps.projects import utils
from recoco.apps.resources.models import Resource
from recoco.apps.tasks import models
from recoco.utils import login

########################################################################
# tasks
########################################################################

#
# list tasks


@pytest.mark.django_db
def test_project_collaborator_can_see_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_collaborator(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.status_code == 200
    assert set(e["id"] for e in response.data) == set(t.id for t in tasks)


@pytest.mark.django_db
def test_can_see_project_tasks_for_site_with_dsresource(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)

    resource_with_ds = baker.make(Resource)
    baker.make(
        DSResource,
        resource=resource_with_ds,
        schema={"number": 42},
    )
    resource = baker.make(Resource)
    baker.make(models.Task, project=project, site=site, public=True, resource=resource)
    baker.make(
        models.Task,
        project=project,
        site=site,
        public=True,
        resource=resource_with_ds,
    )
    utils.assign_collaborator(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.data[0]["resource"]["has_dsresource"]
    assert not response.data[1]["resource"]["has_dsresource"]


@pytest.mark.django_db
def test_task_includes_resource_content_bug_fix(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    resource = baker.make(Resource, sites=[site])
    baker.make(models.Task, project=project, resource=resource, site=site, public=True)
    utils.assign_observer(user, project, site)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.status_code == 200

    task = response.data[0]
    assert task["resource"] is not None


@pytest.mark.django_db
def test_project_observer_can_see_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )

    utils.assign_observer(user, project, site)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.status_code == 200
    assert set(e["id"] for e in response.data) == set(t.id for t in tasks)


@pytest.mark.django_db
def test_regional_actor_can_see_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)

    site = get_current_site(request)

    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_observer(user, project, site)

    client = APIClient()
    with login(client, groups=["example_com_advisor"]) as user:
        url = reverse("project-tasks-list", args=[project.id])
        response = client.get(url)

    assert response.status_code == 200
    assert set(e["id"] for e in response.data) == set(t.id for t in tasks)


@pytest.mark.django_db
def test_project_advisor_can_see_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_advisor(user, project, site)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.status_code == 200
    assert set(e["id"] for e in response.data) == set(t.id for t in tasks)


@pytest.mark.django_db
def test_user_cannot_see_project_tasks_when_not_in_relation(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    baker.make(models.Task, project=project, site=site, public=True)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_anonymous_user_cannot_see_project_tasks(request, project, current_site):
    baker.make(models.Task, project=project, site=current_site, public=True)

    client = APIClient()
    url = reverse("project-tasks-list", args=[project.id])
    response = client.get(url)

    assert response.status_code == 403


#
# create task


@pytest.mark.django_db
def test_project_simple_user_cannot_create_project_task(api_client, project):
    user = baker.make(auth_models.User)
    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = api_client.post(url, data={"order": 0})
    assert response.status_code == 403


@pytest.mark.django_db
def test_project_collaborator_cannot_create_project_task_for_site(api_client, project):
    user = baker.make(auth_models.User)
    utils.assign_collaborator(user, project)
    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])
    response = api_client.post(url, data={"order": 0})
    assert response.status_code == 403


@pytest.mark.django_db
def test_project_advisor_can_create_project_task_for_site(
    api_client, current_site, project
):
    user = baker.make(auth_models.User)
    utils.assign_advisor(user, project)
    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])

    contact = baker.make(Contact, site=current_site)
    resource = baker.make(Resource, sites=[current_site])

    data = {
        "status": 1,
        "visited": False,
        "public": True,
        "priority": 9,
        "order": 0,
        "intent": "the intent",
        "content": "the content",
        "contact_id": contact.id,
        "resource_id": resource.id,
    }
    response = api_client.post(url, data=data)
    assert response.status_code == 201

    created_task = models.Task.objects.filter(project=project).first()
    assert created_task.site == current_site
    assert created_task.project == project
    assert created_task.created_by == user
    assert created_task.intent == data["intent"]
    assert created_task.contact == contact
    assert created_task.resource == resource


@pytest.mark.django_db
def test_project_advisor_can_create_project_task_for_site_no_content(
    api_client, current_site, project
):
    user = baker.make(auth_models.User)
    utils.assign_advisor(user, project)
    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])

    data = {
        "status": 1,
        "visited": False,
        "public": True,
        "priority": 9,
        "order": 0,
        "intent": "the intent",
        "content": "",
    }
    response = api_client.post(url, data=data)
    assert response.status_code == 201

    created_task = models.Task.objects.filter(project=project).first()
    assert created_task.site == current_site
    assert created_task.project == project
    assert created_task.created_by == user
    assert created_task.intent == data["intent"]
    assert created_task.content == data["content"]


@pytest.mark.django_db
def test_cannot_create_project_task_for_site_invalid_contact_or_resource(
    api_client, project
):
    user = baker.make(auth_models.User)
    utils.assign_advisor(user, project)
    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-list", args=[project.id])

    contact = baker.make(Contact)
    response = api_client.post(url, data={"order": 1, "contact_id": contact.id})
    assert response.status_code == 400
    assert "contact_id" in response.data.keys()

    resource = baker.make(Resource)
    response = api_client.post(url, data={"order": 1, "resource_id": resource.id})
    assert response.status_code == 400
    assert "resource_id" in response.data.keys()


#
# update tasks


@pytest.mark.django_db
def test_project_simple_user_cannot_update_project_task(
    api_client, project, current_site
):
    task = baker.make(models.Task, project=project, site=current_site, public=False)
    user = baker.make(auth_models.User)

    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-detail", args=[project.id, task.id])
    response = api_client.patch(url, data={"public": True})

    assert response.status_code == 403


@pytest.mark.django_db
def test_project_advisor_cannot_update_other_project_task_for_site(
    request, project, make_project
):
    user = baker.make(auth_models.User)
    site = get_current_site(request)

    # to test object level perm, user is collaborator on an other project
    other_project = make_project(site=site)
    utils.assign_advisor(user, other_project)

    task = baker.make(models.Task, project=project, site=site, public=False)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-detail", args=[project.id, task.id])
    response = client.patch(url, data={"public": True})

    assert response.status_code == 403

    task.refresh_from_db()
    assert task.public is False


@pytest.mark.django_db
def test_project_collaborator_cannot_update_project_task_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(models.Task, project=project, site=site, public=False)

    utils.assign_collaborator(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-detail", args=[project.id, task.id])
    response = client.patch(url, data={"public": True})

    assert response.status_code == 403

    task.refresh_from_db()
    assert task.public is False


@pytest.mark.django_db
def test_project_advisor_can_update_project_task_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(models.Task, project=project, site=site, public=False)

    utils.assign_advisor(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-detail", args=[project.id, task.id])
    response = client.patch(url, data={"public": True})

    assert response.status_code == 200

    task.refresh_from_db()
    assert task.public is True


@pytest.mark.django_db
def test_project_advisor_can_update_project_task_for_site_no_content(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(
        models.Task, project=project, site=site, public=False, content="blabla"
    )

    utils.assign_advisor(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-detail", args=[project.id, task.id])
    response = client.patch(url, data={"content": ""})

    assert response.status_code == 200

    task.refresh_from_db()
    assert task.content == ""


#
# delete tasks


@pytest.mark.django_db
def test_project_simple_user_cannot_delete_project_task(
    api_client, project, current_site
):
    task = baker.make(models.Task, project=project, site=current_site, public=False)
    user = baker.make(auth_models.User)

    with login(api_client, user=user):
        url = reverse("project-tasks-detail", args=[project.id, task.id])
        response = api_client.delete(url)

        assert response.status_code == 403
    assert models.Task.objects.filter(pk=task.id).exists()


@pytest.mark.django_db
def test_project_advisor_cannot_delete_other_project_task_for_site(
    request, project, make_project, current_site
):
    user = baker.make(auth_models.User)

    # to test object level perm, user is collaborator on an other project
    other_project = make_project(site=current_site)
    utils.assign_advisor(user, other_project)

    task = baker.make(models.Task, project=project, site=current_site, public=False)

    client = APIClient()
    with login(client, user=user):
        url = reverse("project-tasks-detail", args=[project.id, task.id])
        response = client.delete(url)

        assert response.status_code == 403
    assert models.Task.objects.filter(pk=task.id).exists()


@pytest.mark.django_db
def test_project_collaborator_cannot_delete_project_task_for_site(
    request, project, current_site, api_client
):
    user = baker.make(auth_models.User)
    task = baker.make(models.Task, project=project, site=current_site, public=False)

    utils.assign_collaborator(user, project)

    with login(api_client, user=user):
        url = reverse("project-tasks-detail", args=[project.id, task.id])
        response = api_client.delete(url)

        assert response.status_code == 403
    assert models.Task.objects.filter(pk=task.id).exists()


@pytest.mark.django_db
def test_project_advisor_can_delete_project_task_for_site(
    request, project, current_site, api_client
):
    user = baker.make(auth_models.User)
    task = baker.make(models.Task, project=project, site=current_site, public=False)

    utils.assign_advisor(user, project)

    with login(api_client, user=user):
        url = reverse("project-tasks-detail", args=[project.id, task.id])
        response = api_client.delete(url)
        assert response.status_code == 204

    assert not models.Task.objects.filter(pk=task.id).exists()


##################
# mark task as visited
##################


@pytest.mark.django_db
def test_project_collaborator_can_mark_task_as_visited(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(
        models.Task, project=project, site=site, public=True, visited=False
    )

    utils.assign_collaborator(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-mark-visited", args=[project.id, task.id])
    response = client.post(url)

    assert response.status_code == 204

    task.refresh_from_db()
    assert task.visited is True


@pytest.mark.django_db
def test_project_collaborator_cannot_mark_task_as_visited_if_draft(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(
        models.Task, project=project, site=site, public=False, visited=False
    )

    utils.assign_collaborator(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-mark-visited", args=[project.id, task.id])
    response = client.post(url)

    assert response.status_code == 403

    task.refresh_from_db()
    assert task.visited is False


@pytest.mark.django_db
def test_project_hijacked_collaborator_cannot_mark_task_as_visited(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(
        models.Task, project=project, site=site, public=True, visited=False
    )

    utils.assign_collaborator(user, project)

    client = APIClient()
    user.is_hijacked = True
    client.force_authenticate(user=user)
    url = reverse("project-tasks-mark-visited", args=[project.id, task.id])
    response = client.post(url)

    assert response.status_code == 304

    task.refresh_from_db()
    assert task.visited is False


@pytest.mark.django_db
def test_project_task_not_marked_as_visited_if_not_collaborator(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(
        models.Task, project=project, site=site, public=True, visited=False
    )

    utils.assign_advisor(user, project, site)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-mark-visited", args=[project.id, task.id])
    response = client.post(url)

    assert response.status_code == 304

    task.refresh_from_db()
    assert task.visited is False


#
# move tasks


@pytest.mark.django_db
def test_non_project_user_cannot_move_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, tasks[0].id])
    response = client.post(url, data={"above": tasks[1].id})

    assert response.status_code == 403


@pytest.mark.django_db
def test_project_advisor_cannot_move_above_unknown_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(models.Task, project=project, site=site, public=True)
    utils.assign_advisor(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, task.id])
    response = client.post(url, data={"above": 0})

    assert response.status_code == 404


@pytest.mark.django_db
def test_project_collaborator_can_move_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_collaborator(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, tasks[0].id])
    response = client.post(url, data={"above": tasks[1].id})

    assert response.status_code == 200
    assert response.data == {"status": "insert above done"}


@pytest.mark.django_db
def test_project_observer_can_move_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_observer(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, tasks[0].id])
    response = client.post(url, data={"below": tasks[1].id})

    assert response.status_code == 200
    assert response.data == {"status": "insert below done"}


@pytest.mark.django_db
def test_project_observer_can_move_project_task_to_top(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_observer(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, tasks[1].id])
    response = client.post(url, data={"top": True})

    assert response.status_code == 200
    assert response.data == {"status": "insert top done"}


@pytest.mark.django_db
def test_project_observer_can_move_project_task_to_bottom(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_observer(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, tasks[0].id])
    response = client.post(url, data={"bottom": True})

    assert response.status_code == 200
    assert response.data == {"status": "insert bottom done"}


@pytest.mark.django_db
def test_project_advisor_can_move_project_tasks_for_site(request, project):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )
    utils.assign_advisor(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-move", args=[project.id, tasks[0].id])
    response = client.post(url, data={"above": tasks[1].id})

    assert response.status_code == 200


@pytest.mark.django_db
def test_anonymous_user_cannot_move_project_tasks_for_site(request, project):
    site = get_current_site(request)
    tasks = baker.make(
        models.Task, project=project, site=site, public=True, _quantity=2
    )

    client = APIClient()
    url = reverse("project-tasks-move", args=[project.id, tasks[0].id])
    response = client.post(url, data={"above": tasks[1].id})

    assert response.status_code == 403


########################################################################
# Tasks notification
########################################################################

#
# fetch notifications


@pytest.mark.django_db
def test_project_task_notifications_list_closed_to_anonymous_user(request, project):
    site = get_current_site(request)
    task = baker.make(models.Task, project=project, site=site, public=True)

    client = APIClient()
    url = reverse("project-tasks-notifications-list", args=[project.id, task.id])
    response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role",
    [
        "random",
        "collaborator",
        "advisor",
    ],
)
def test_project_task_notifications_list_returns_notifications_of_advisor(
    request, project, role
):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(models.Task, project=project, site=site, public=True)

    # a notification on task itself
    notify.send(
        sender=baker.make(auth_models.User),
        recipient=user,
        verb=verbs.Recommendation.CREATED,
        action_object=task,
        target=project,
        private=False,
    )

    match role:
        case "collaborator":
            utils.assign_collaborator(user, project)
        case "advisor":
            utils.assign_advisor(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse("project-tasks-notifications-list", args=[project.id, task.id])
    response = client.get(url)

    assert response.status_code == 200
    assert len(response.data) == 1

    first = response.data[0]
    expected_fields = [
        "action_object",
        "actor",
        "id",
        "timestamp",
        "verb",
    ]
    assert set(first) == set(expected_fields)


#
# mark all notifications as read


# todo make versions for different user roles
@pytest.mark.parametrize(
    "role",
    [
        "random",  # can happen if someone has been removed but is not general
        "collaborator",
        "advisor",
    ],
)
@pytest.mark.django_db
def test_project_task_notifications_mark_read_updates_notifications_of_advisor(
    request, project, role
):
    user = baker.make(auth_models.User)
    site = get_current_site(request)
    task = baker.make(models.Task, project=project, site=site, public=True)

    # a notification on task itself
    notify.send(
        sender=baker.make(auth_models.User),
        recipient=user,
        verb=verbs.Recommendation.CREATED,
        action_object=task,
        target=project,
        private=False,
    )

    assert user.notifications.unread().count() == 1

    match role:
        case "collaborator":
            utils.assign_collaborator(user, project)
        case "advisor":
            utils.assign_advisor(user, project)

    client = APIClient()
    client.force_authenticate(user=user)
    url = reverse(
        "project-tasks-notifications-mark-all-as-read", args=[project.id, task.id]
    )
    response = client.post(url)

    assert response.status_code == 200
    assert response.data == {}
    assert user.notifications.unread().count() == 0


# -- recommendations


@pytest.mark.django_db
def test_assigned_switchtender_should_see_recommendations(request):
    site = get_current_site(request)
    task = baker.make(models.Task, site=site, project__sites=[site])

    client = APIClient()

    with login(client) as user:
        utils.assign_advisor(user, task.project)

        url = reverse("project-tasks-list", args=[task.project.id])
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_unassigned_switchtender_should_not_see_recommendations(request):
    site = get_current_site(request)
    task = baker.make(models.Task, site=site, project__sites=[site])
    other_project = baker.make(project_models.Project, sites=[site])

    client = APIClient()

    with login(client) as user:
        utils.assign_advisor(user, other_project)

        url = reverse("project-tasks-list", args=[task.project.id])
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_unassigned_user_should_not_see_recommendations(request):
    site = get_current_site(request)
    task = baker.make(models.Task, site=site, project__sites=[site])

    client = APIClient()

    with login(client):
        url = reverse("project-tasks-list", args=[task.project.id])
        response = client.get(url)

    assert response.status_code == 403


########################################################################
# task followups
########################################################################


@pytest.mark.parametrize("group", ["example_com_staff", "example_com_advisor"])
@pytest.mark.django_db
def test_task_followups_list_is_not_available_across_sites(
    api_client, make_project, group
):
    other_site = baker.make(Site, domain="other-site.example.com")
    project = make_project(site=other_site)
    task = baker.make(models.Task, project=project, site=other_site, public=True)

    with login(api_client, groups=[group]):
        url = reverse("project-tasks-followups-list", args=[project.id, task.id])
        response = api_client.get(url)

    assert response.status_code == 404


@pytest.mark.parametrize("group", ["example_com_staff", "example_com_advisor"])
@pytest.mark.django_db
def test_task_followup_detail_is_not_available_across_sites(
    api_client, make_project, settings, group
):
    other_site = baker.make(Site, domain="other-site.example.com")
    project = make_project(site=other_site)
    task = baker.make(models.Task, project=project, site=other_site, public=True)
    with settings.SITE_ID.override(other_site.pk):
        followup = baker.make(models.TaskFollowup, task=task)

    with login(api_client, groups=[group]):
        url = reverse(
            "project-tasks-followups-detail", args=[project.id, task.id, followup.id]
        )
        response = api_client.get(url)

    assert response.status_code == 404


@pytest.mark.parametrize("group", ["example_com_staff", "example_com_advisor"])
@pytest.mark.django_db
def test_task_followups_list_is_available_on_current_site(
    api_client, current_site, project, group
):
    task = baker.make(models.Task, project=project, site=current_site, public=True)
    followup = baker.make(models.TaskFollowup, task=task)

    with login(api_client, groups=[group]):
        url = reverse("project-tasks-followups-list", args=[project.id, task.id])
        response = api_client.get(url)

    assert response.status_code == 200
    assert [f["id"] for f in response.data] == [followup.id]


@pytest.mark.parametrize("group", ["example_com_staff", "example_com_advisor"])
@pytest.mark.django_db
def test_task_followup_detail_is_available_on_current_site(
    api_client, current_site, project, group
):
    task = baker.make(models.Task, project=project, site=current_site, public=True)
    followup = baker.make(models.TaskFollowup, task=task)

    with login(api_client, groups=[group]):
        url = reverse(
            "project-tasks-followups-detail", args=[project.id, task.id, followup.id]
        )
        response = api_client.get(url)

    assert response.status_code == 200
    assert response.data["id"] == followup.id


@pytest.mark.django_db
def test_project_collaborator_can_create_task_followup(
    api_client, current_site, project
):
    user = baker.make(auth_models.User)
    utils.assign_collaborator(user, project)
    task = baker.make(models.Task, project=project, site=current_site, public=True)

    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-followups-list", args=[project.id, task.id])
    response = api_client.post(url, data={"comment": "hey", "status": models.Task.DONE})

    assert response.status_code == 201

    followup = task.followups.get()
    assert followup.who == user

    task.refresh_from_db()
    assert task.status == models.Task.DONE


@pytest.mark.django_db
def test_task_followup_cannot_be_created_on_task_of_another_project(
    api_client, current_site, project, make_project
):
    user = baker.make(auth_models.User)
    utils.assign_collaborator(user, project)
    other_task = baker.make(
        models.Task,
        project=make_project(),
        site=current_site,
        public=True,
        status=models.Task.PROPOSED,
    )

    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-followups-list", args=[project.id, other_task.id])
    response = api_client.post(url, data={"comment": "hey", "status": models.Task.DONE})

    assert response.status_code == 404
    assert other_task.followups.count() == 0

    other_task.refresh_from_db()
    assert other_task.status == models.Task.PROPOSED


@pytest.mark.django_db
def test_task_followup_cannot_be_created_on_task_of_another_site(
    api_client, project, make_project
):
    user = baker.make(auth_models.User)
    utils.assign_collaborator(user, project)
    other_site = baker.make(Site, domain="other-site.example.com")
    other_site_task = baker.make(
        models.Task, project=make_project(site=other_site), site=other_site, public=True
    )

    api_client.force_authenticate(user=user)
    url = reverse("project-tasks-followups-list", args=[project.id, other_site_task.id])
    response = api_client.post(url, data={"comment": "hey"})

    assert response.status_code == 404
    assert other_site_task.followups.count() == 0


#################################################################
# Activity flags
#################################################################


@pytest.mark.django_db
def test_project_collaborator_cannot_publish_project_task_for_site(
    request, client, project_ready, current_site
):
    user = baker.make(auth_models.User)
    task = baker.make(
        models.Task, project=project_ready, site=current_site, public=False
    )
    utils.assign_collaborator(user, project_ready)

    url = reverse("project-tasks-publish", args=[project_ready.id, task.id])
    with login(client, user=user):
        response = client.post(url)

    assert response.status_code == 403

    task.refresh_from_db()
    assert task.public is False


@pytest.mark.django_db
def test_project_advisor_can_publish_project_task_for_site(
    request, client, project_ready, current_site
):
    user = baker.make(auth_models.User)
    task = baker.make(
        models.Task, project=project_ready, site=current_site, public=False
    )

    utils.assign_advisor(user, project_ready)
    assert not Message.objects.filter(
        nodes__recommendationnode__recommendation_id=task.id
    ).exists()

    url = reverse("project-tasks-publish", args=[project_ready.id, task.id])
    with login(client, user=user):
        response = client.post(url)

    assert response.status_code == 200
    assert response.data["public"] is True
    assert response.data["message"] is not None
    assert Message.objects.filter(
        nodes__recommendationnode__recommendation_id=task.id
    ).exists()

    task.refresh_from_db()
    assert task.public is True


@pytest.mark.django_db
def test_project_user_cannot_publish_already_published_task(
    request, client, project_ready, current_site
):
    user = baker.make(auth_models.User)
    task = baker.make(
        models.Task, project=project_ready, site=current_site, public=True
    )

    utils.assign_advisor(user, project_ready)

    url = reverse("project-tasks-publish", args=[project_ready.id, task.id])
    with login(client, user=user):
        response = client.post(url)

    assert response.status_code == 422
    assert response.data == "Recommendation has already been published"

    task.refresh_from_db()
    assert task.public is True


########################################################################
# tasks are limited to the active projects of the current site
########################################################################


@pytest.mark.django_db
def test_project_tasks_are_not_available_across_sites(api_client, make_project):
    project = make_project(site=baker.make(Site))
    user = baker.make(auth_models.User)
    assign_perm("projects.view_tasks", user, project)

    api_client.force_authenticate(user=user)
    response = api_client.get(reverse("project-tasks-list", args=[project.id]))

    assert response.status_code == 404


@pytest.mark.django_db
def test_project_tasks_are_not_available_for_deleted_project(api_client, make_project):
    project = make_project(deleted=timezone.now())
    user = baker.make(auth_models.User)
    assign_perm("projects.view_tasks", user, project)

    api_client.force_authenticate(user=user)
    response = api_client.get(reverse("project-tasks-list", args=[project.id]))

    assert response.status_code == 404
