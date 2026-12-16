# encoding: utf-8

"""
Tests for project application

authors: raphael.marvie@beta.gouv.fr, guillaume.libersat@beta.gouv.fr
created: 2022-01-18 10:11:56 CEST
"""

import pytest
from django.conf import settings
from django.contrib.auth import models as auth
from django.contrib.sites import models as sites_models
from django.contrib.sites.shortcuts import get_current_site
from model_bakery import baker

from recoco import verbs
from recoco.apps.geomatics import models as geomatics
from recoco.apps.projects.utils import (
    assign_advisor,
    assign_collaborator,
    reactivate_if_necessary,
)
from recoco.utils import truncate_string

from .. import models, utils


@pytest.mark.django_db
def test_get_regional_actors_for_project(client, request, make_project):
    group_current_site = auth.Group.objects.get(name="example_com_advisor")
    group_other_site, _ = auth.Group.objects.get_or_create(name="another_com_advisor")

    dept62 = baker.make(geomatics.AdministrativeUnit1, code="62")
    dept80 = baker.make(geomatics.AdministrativeUnit1, code="80")
    dept59 = baker.make(geomatics.AdministrativeUnit1, code="59")

    site = get_current_site(request)

    switchtenderA = baker.make(auth.User, groups=[group_current_site])
    switchtenderA.profile.admin_units_1.set([dept62, dept80])

    switchtenderB = baker.make(auth.User, groups=[group_current_site])
    switchtenderB.profile.admin_units_1.set([dept59, dept80])

    switchtenderC = baker.make(auth.User, groups=[group_current_site])
    switchtenderC.profile.admin_units_1.set([])

    switchtenderD = baker.make(auth.User, groups=[group_other_site])
    switchtenderD.profile.admin_units_1.set([dept59, dept62])

    project = make_project(site=site, status="READY", commune__admin_unit_1=dept62)

    selected_actors = utils.get_regional_actors_for_project(site, project)

    assert len(selected_actors) == 1
    assert switchtenderA in selected_actors
    assert switchtenderB not in selected_actors
    assert switchtenderC not in selected_actors
    assert switchtenderD not in selected_actors


@pytest.mark.django_db
def test_check_if_switchtends_any_project(request, client, project):
    current_site = get_current_site(request)

    group = auth.Group.objects.get(name="example_com_advisor")

    dept62 = baker.make(geomatics.AdministrativeUnit1, code="62")

    switchtender = baker.make(auth.User, groups=[group])
    switchtender.profile.admin_units_1.set([dept62])

    userA = baker.make(auth.User)
    userB = baker.make(auth.User)

    assign_advisor(userA, project, current_site)

    assert utils.can_administrate_project(project=None, user=userA)
    assert not utils.can_administrate_project(project=None, user=userB)


# get_projects_for_users
@pytest.mark.django_db
def test_get_projects_for_user_honors_draft_if_owner(request, make_project):
    current_site = get_current_site(request)

    userA = baker.make(auth.User)
    userB = baker.make(auth.User)
    project = make_project(site=current_site, status="DRAFT")

    assign_collaborator(userA, project, is_owner=True)
    assign_collaborator(userB, project)

    assert len(utils.get_projects_for_user(userA, current_site)) == 1
    assert len(utils.get_projects_for_user(userB, current_site)) == 0


@pytest.mark.django_db
def test_get_projects_for_user_honors_multisite(request, make_project):
    current_site = get_current_site(request)
    other_site = baker.make(sites_models.Site)

    user = baker.make(auth.User)
    project = make_project(status="READY")
    project.project_sites.create(site=other_site, status="DRAFT")

    assign_collaborator(user, project)

    assert len(utils.get_projects_for_user(user, current_site)) == 1
    assert len(utils.get_projects_for_user(user, other_site)) == 0


@pytest.mark.django_db
def test_assign_nonowner_collaborator_while_already_owner(request, client, project):
    member = baker.make(auth.User)

    assign_collaborator(member, project, is_owner=True)
    assign_collaborator(member, project)


@pytest.mark.django_db
def test_assign_owner_collaborator_while_already_nonowner(request, client, project):
    member = baker.make(auth.User)

    assign_collaborator(member, project, is_owner=False)
    assign_collaborator(member, project, is_owner=True)


@pytest.mark.django_db
def test_assign_owner_collaborator_while_already_another_nonowner(
    request, client, project
):
    owner = baker.make(auth.User)
    member = baker.make(auth.User)

    assign_collaborator(owner, project, is_owner=True)
    assign_collaborator(member, project, is_owner=True)

    assert project.projectmember_set.count() == 2

    owner_ms = project.projectmember_set.get(member=owner)
    member_ms = project.projectmember_set.get(member=member)

    assert owner_ms.is_owner is True
    assert member_ms.is_owner is False


@pytest.mark.django_db
def test_assign_role_rejects_observer(current_site, project):
    user = baker.make(auth.User)

    with pytest.raises(ValueError):
        utils.assign_role(user, project, "OBSERVER", current_site)

    assert not models.ProjectSwitchtender.objects.filter(project=project).exists()


@pytest.mark.django_db
def test_remove_role_rejects_observer(current_site, project):
    advisor = baker.make(auth.User)
    assign_advisor(advisor, project, current_site)

    with pytest.raises(ValueError):
        utils.remove_role(advisor, project, "OBSERVER", current_site)

    assert utils.get_roles(advisor, project, current_site) == ["ADVISOR"]


@pytest.mark.django_db
def test_get_advising_context_for_project():
    user = baker.make(auth.User)
    project = baker.make(models.Project)

    assert utils.get_advising_context_for_project(user, project) == (
        None,
        {
            "is_advisor": False,
            "is_observer": False,
        },
    )

    assign_advisor(user, project)
    advisor = models.ProjectSwitchtender.objects.get(switchtender=user, project=project)

    assert utils.get_advising_context_for_project(user, project) == (
        advisor,
        {
            "is_advisor": True,
            "is_observer": False,
        },
    )

    advisor.is_observer = True
    advisor.save()

    assert utils.get_advising_context_for_project(user, project) == (
        advisor,
        {
            "is_advisor": False,
            "is_observer": True,
        },
    )


@pytest.mark.django_db
def test_is_advisor_for_project():
    user = baker.make(auth.User)
    project = baker.make(models.Project)
    assert not utils.is_advisor_for_project(user, project)
    assign_advisor(user, project)
    assert utils.is_advisor_for_project(user, project)


########################################################################
# test for truncate string from models (to be moved to utils)
########################################################################

testdata = (
    ("", 10, ""),  # empty string
    ("abcd efg", 10, "abcd efg"),  # string smaller that max length
    ("abcd efghi", 10, "abcd efghi"),  # string equals max length
    ("abcd efg h ij", 10, "abcd efg h…"),  # last word complete
    ("abcd efgh ij", 10, "abcd efgh…"),  # backtrack to full word
)


@pytest.mark.parametrize("string,length,expected", testdata)
def test_truncate_string(string, length, expected):
    assert truncate_string(string, length) == expected


# ----------------------------------------------
# Notification helpers
# ----------------------------------------------
@pytest.mark.django_db
def test_notify_advisors_of_project(project_ready, request):
    sender = baker.make(auth.User)
    notification = {
        "sender": sender,
        "verb": verbs.Project.BECAME_ADVISOR,
        "action_object": project_ready,
        "target": project_ready,
    }

    # create a few advisors on 3 different sites
    current_site = get_current_site(request)
    second_site = baker.make(sites_models.Site, name="second")

    userA = baker.make(auth.User)
    userB = baker.make(auth.User)

    assign_advisor(userA, project_ready, current_site)
    assign_advisor(userB, project_ready, second_site)

    utils.notify_advisors_of_project(project_ready, notification)

    with settings.SITE_ID.override(current_site):
        assert userA.notifications(manager="on_site").count() == 1
        assert userB.notifications(manager="on_site").count() == 0

    with settings.SITE_ID.override(second_site):
        assert userA.notifications(manager="on_site").count() == 0
        assert userB.notifications(manager="on_site").count() == 1


@pytest.mark.django_db
def test_notify_members_of_project(project_ready, request):
    sender = baker.make(auth.User)
    notification = {
        "sender": sender,
        "verb": verbs.Project.BECAME_ADVISOR,
        "action_object": project_ready,
        "target": project_ready,
    }

    # create a few advisors on 3 different sites
    current_site = get_current_site(request)
    second_site = baker.make(sites_models.Site, name="second")

    userA = baker.make(auth.User)
    userB = baker.make(auth.User)

    assign_collaborator(userA, project_ready)
    assign_collaborator(userB, project_ready)

    with settings.SITE_ID.override(second_site):
        utils.notify_members_of_project(project_ready, notification)

        assert userA.notifications(manager="on_site").count() == 0
        assert userB.notifications(manager="on_site").count() == 0

    with settings.SITE_ID.override(current_site):
        assert userA.notifications(manager="on_site").count() == 1
        assert userB.notifications(manager="on_site").count() == 1


@pytest.mark.django_db
def test_reactivation_by_activity_does_not_remember(project_ready):
    reactivate_if_necessary(project_ready)
    assert project_ready.last_manual_reactivation is None


# ----------------------------------------------
# in_allowed_departments
# ----------------------------------------------
# Regression tests for the geomatics i18n Phase 2 migration: AdministrativeUnit1's
# primary key moved from `code` (a string) to a surrogate `id` (an integer),
# so comparing `project.commune.admin_unit_1_id` against a list of `code`
# values would always be False after the migration (right table, wrong
# column - see GEOMATIC_I18N.md).
@pytest.mark.django_db
def test_in_allowed_departments_true_when_no_restriction(project):
    user = baker.make(auth.User)
    assert utils.in_allowed_departments(user, project) is True


@pytest.mark.django_db
def test_in_allowed_departments_true_when_project_department_is_allowed(
    request, make_project
):
    current_site = get_current_site(request)
    dept = baker.make(geomatics.AdministrativeUnit1, code="62")
    user = baker.make(auth.User)
    user.profile.admin_units_1.set([dept])

    project = make_project(site=current_site, commune__admin_unit_1=dept)

    assert utils.in_allowed_departments(user, project) is True


@pytest.mark.django_db
def test_in_allowed_departments_false_when_project_department_is_not_allowed(
    request, make_project
):
    current_site = get_current_site(request)
    allowed_dept = baker.make(geomatics.AdministrativeUnit1, code="62")
    other_dept = baker.make(geomatics.AdministrativeUnit1, code="80")
    user = baker.make(auth.User)
    user.profile.admin_units_1.set([allowed_dept])

    project = make_project(site=current_site, commune__admin_unit_1=other_dept)

    assert not utils.in_allowed_departments(user, project)


# eof
