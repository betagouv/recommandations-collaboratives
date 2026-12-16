from urllib.parse import urlparse

import pytest
from actstream.models import Action
from django.contrib.auth import get_user
from django.contrib.auth import models as auth
from django.contrib.auth.models import User
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.core import mail
from django.urls import reverse
from guardian.shortcuts import assign_perm
from model_bakery import baker
from model_bakery.recipe import Recipe
from notifications.models import Notification

from recoco import verbs
from recoco.apps.geomatics import models as geomatics
from recoco.apps.home import models as home_models
from recoco.apps.home.adapters import UVAccountAdapter
from recoco.apps.invites import models as invites_models
from recoco.apps.onboarding import models as onboarding_models
from recoco.apps.projects import models as projects_models
from recoco.apps.survey import models as survey_models
from recoco.utils import confirm_mail, login


#########################################
# Onboarding: Step1, project info
#########################################
@pytest.mark.django_db
def test_onboarding_page_is_reachable(request, client):
    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
    )

    url = reverse("onboarding-project")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_performing_onboarding_creates_a_new_project(request, client):
    site = get_current_site(request)
    baker.make(home_models.SiteConfiguration, site=site)

    data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    with login(client):
        response = client.post(reverse("onboarding-project"), data=data)
        assert response.status_code == 302

    project = projects_models.Project.on_site.first()
    assert project
    assert project.name == data["name"]
    assert project.project_sites.current().status == "DRAFT"
    assert project.project_sites.current().is_origin is True
    assert len(project.ro_key) == 32


@pytest.mark.django_db
def test_performing_onboarding_creates_notif_and_action(request, client):
    site = get_current_site(request)
    baker.make(home_models.SiteConfiguration, site=site)
    moderator = baker.make(User)
    assign_perm("moderate_projects", moderator, site)

    data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    with login(client) as submitter:
        response = client.post(reverse("onboarding-project"), data=data)
        assert response.status_code == 302

    project = projects_models.Project.on_site.first()

    action = Action.objects.filter(verb=verbs.Project.SUBMITTED_BY).first()
    assert action.action_object == project
    assert action.actor == submitter

    assert not Action.objects.filter(verb=verbs.Project.INVITATION_OWNER).exists()

    notif = Notification.objects.filter(verb=verbs.Project.SUBMITTED_BY).first()
    assert notif.action_object == project
    assert notif.actor == submitter


@pytest.mark.django_db
def test_anonymous_performing_onboarding_creates_a_project_creation_request(
    request, client
):
    site = get_current_site(request)
    baker.make(home_models.SiteConfiguration, site=site)

    data = {
        "name": "a project",
        "email": "hello@recoco.fr",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    client.post(reverse("onboarding-project"), data=data, follow=True)

    assert (
        projects_models.ProjectCreationRequest.on_site.filter(
            email=data["email"]
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_performing_onboarding_with_survey_fills_it(request, client):
    site = get_current_site(request)

    survey = baker.make(survey_models.Survey)

    survey_simple_question = baker.make(
        survey_models.Question, question_set__survey=survey
    )
    survey_qcm_question = baker.make(
        survey_models.Question, question_set__survey=survey
    )
    baker.make(
        survey_models.Choice, question=survey_qcm_question, text="no", value="no"
    )

    baker.make(
        home_models.SiteConfiguration,
        site=site,
        onboarding_questions=[survey_simple_question, survey_qcm_question],
        project_survey=survey,
    )

    data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
        f"q{survey_simple_question.id}-comment": "blah",
        f"q{survey_qcm_question.id}-answer": "no",
    }

    with login(client):
        response = client.post(reverse("onboarding-project"), data=data)
        assert response.status_code == 302

    project = projects_models.Project.on_site.first()
    assert project

    session = project.survey_session
    assert session


@pytest.mark.django_db
def test_anonymous_onboarding_continues_to_user_step_when_valid(request, client):
    onboarding = onboarding_models.Onboarding.objects.first()

    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
        onboarding=onboarding,
    )

    data = {
        "email": "a@exAmpLe.Com",
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    baker.make(auth.User, email=data["email"].lower(), username=data["email"])

    response = client.post(reverse("onboarding-project"), data=data)
    assert response.status_code == 302


@pytest.mark.django_db
def test_logged_in_onboarding_continues_to_user_step_when_valid(request, client):
    onboarding = onboarding_models.Onboarding.objects.first()

    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
        onboarding=onboarding,
    )

    data = {
        "email": "a@exAmpLe.Com",
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    user = baker.make(auth.User, email=data["email"].lower(), username=data["email"])

    with login(client, user=user):
        response = client.post(reverse("onboarding-project"), data=data, follow=True)
    last_url, status_code = response.redirect_chain[-1]
    assert status_code == 302
    p = projects_models.Project.objects.first()
    assert last_url.startswith(reverse("onboarding-summary", args=[p.id]))
    assert len(mail.outbox) == 1  # owner notification


#########################################
# Onboarding: Step2, user info
#########################################
@pytest.mark.django_db
def test_performing_onboarding_signup_with_existing_user_redirects_to_signin(
    request, client
):
    current_site = get_current_site(request)

    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
    )

    user = baker.make(auth.User, username="bob@bob.fr")

    user_count = auth.User.objects.count()

    data = {
        "email": user.username,
        "phone": "0610101010",
        "role": "Ouistiti",
        "password1": "!correctPassword01",
        "password2": "!correctPassword01",
        "first_name": "john",
        "last_name": "doe",
        "org_name": "MyOrg",
    }

    project_creation_request = baker.make(
        projects_models.ProjectCreationRequest, email=user.username, site=current_site
    )

    session = client.session
    session["onboarding_uuid"] = str(project_creation_request.uuid)
    session.save()

    response = client.post(reverse("onboarding-signup"), data=data, follow=True)
    last_url, status_code = response.redirect_chain[-1]
    assert status_code == 302
    assert last_url.startswith(reverse("onboarding-signin"))

    # make sure we didn't create another user
    assert auth.User.objects.count() == user_count

    user.refresh_from_db()

    # Make sure the original user wasn't altered
    assert user.profile.organization_position != data["role"]
    assert user.first_name != data["first_name"]
    assert user.last_name != data["last_name"]
    assert user.email != data["email"]
    assert not user.profile.organization
    assert user.profile.phone_no != data["phone"]

    # present if logged_in
    assert not client.session.get("_auth_user_id", None)


@pytest.mark.django_db
def test_onboarding_with_account_on_other_site_redirects_to_signin(request, client):
    onboarding = onboarding_models.Onboarding.objects.first()

    current_site = get_current_site(request)
    other_site = baker.make(Site)

    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
        onboarding=onboarding,
    )

    data = {
        "email": "a@exAmpLe.Com",
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    user = baker.make(auth.User, email=data["email"].lower(), username=data["email"])
    user.profile.sites.add(other_site)

    # We need a ProjectCreationRequest matching the user for this view
    project_creation_request = baker.make(
        projects_models.ProjectCreationRequest, email=user.email, site=current_site
    )

    session = client.session
    session["onboarding_uuid"] = str(project_creation_request.uuid)
    session.save()

    response = client.post(reverse("onboarding-project"), data=data, follow=True)
    last_url, status_code = response.redirect_chain[-1]
    assert status_code == 302
    assert last_url.startswith(reverse("onboarding-signin"))


@pytest.mark.django_db
def test_onboarding_with_nonexisting_account_requests_info_from_user(request, client):
    current_site = get_current_site(request)

    onboarding = onboarding_models.Onboarding.objects.first()

    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
        onboarding=onboarding,
    )

    data = {
        "email": "a@eXampLe.com",
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    # We need a ProjectCreationRequest matching the user for this view
    project_creation_request = baker.make(
        projects_models.ProjectCreationRequest, email=data["email"], site=current_site
    )

    session = client.session
    session["onboarding_uuid"] = str(project_creation_request.uuid)
    session.save()

    response = client.get(reverse("onboarding-signup"), data=data)
    assert response.status_code == 200


@pytest.mark.django_db
def test_onboarding_signup_redirects_to_project_form_when_logged_in_if_no_project(
    request, client
):
    current_site = get_current_site(request)

    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
    )

    with login(client):
        response = client.post(reverse("onboarding-signup"), follow=True)
        last_url, status_code = response.redirect_chain[-1]
        assert status_code == 302

        assert last_url == reverse("onboarding-project")


def setups_onboarding_signup(current_site, client):
    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
    )

    user_data = {
        "email": "a@example.com",
        "phone": "0610101010",
        "role": "Ouistiti",
        "password1": "!correctPassword01",
        "password2": "!correctPassword01",
        "first_name": "john",
        "last_name": "doe",
        "org_name": "MyOrg",
    }

    # We need a ProjectCreationRequest matching the user for this view
    project_creation_request = baker.make(
        projects_models.ProjectCreationRequest,
        project__sites=[current_site],
        email=user_data["email"],
        site=current_site,
    )

    session = client.session
    session["onboarding_uuid"] = str(project_creation_request.uuid)
    session["project_id"] = project_creation_request.project.id
    session.save()

    return user_data


@pytest.mark.django_db
def test_performing_onboarding_signup_create_a_new_user(request, client, current_site):
    user_data = setups_onboarding_signup(current_site, client)
    client.post(reverse("onboarding-signup"), data=user_data, follow=True)

    # the user and profile are filled according to provided information
    user = auth.User.objects.get(username=user_data["email"])
    assert user.email == user_data["email"]
    assert user.first_name == user_data["first_name"]
    assert user.last_name == user_data["last_name"]
    assert current_site in user.profile.sites.all()
    assert user.profile.organization.name == user_data["org_name"]
    assert user.profile.organization_position == user_data["role"]
    assert user.profile.phone_no == user_data["phone"]


@pytest.mark.django_db
def test_onboarding_confirm_email_redirects_to_summary(
    request, client, mocker, current_site
):
    spy_adapter = mocker.spy(UVAccountAdapter, "get_email_confirmation_url")
    user_data = setups_onboarding_signup(current_site, client)
    response = client.post(reverse("onboarding-signup"), data=user_data, follow=True)

    last_url, status_code = response.redirect_chain[-1]
    assert status_code == 302
    assert last_url == reverse("account_email_verification_sent")
    assert len(mail.outbox) == 1  # verification email only at this point

    project = projects_models.Project.objects.last()

    confirm_email_url = spy_adapter.spy_return
    response = client.get(confirm_email_url, follow=True)
    last_url, status_code = response.redirect_chain[-1]
    assert last_url == reverse("onboarding-summary", args=(project.pk,))
    assert len(mail.outbox) == 2  # owner notification only at the end


@pytest.mark.django_db
def test_performing_onboarding_without_session_key_redirects_to_project_onboarding(
    request, client
):
    current_site = get_current_site(request)

    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
    )

    user = baker.make(auth.User, username="bob@bob.fr")

    data = {
        "email": user.username,
        "phone": "0610101010",
        "role": "Ouistiti",
        "password1": "!correctPassword01",
        "password2": "!correctPassword01",
        "first_name": "john",
        "last_name": "doe",
        "org_name": "MyOrg",
    }

    baker.make(
        projects_models.ProjectCreationRequest, email=user.username, site=current_site
    )

    response = client.post(reverse("onboarding-signup"), data=data, follow=True)
    last_url, status_code = response.redirect_chain[-1]
    assert status_code == 302
    assert last_url.startswith(reverse("onboarding-project"))


## Notifications ##


@pytest.mark.django_db
def test_performing_onboarding_sends_notification_to_project_moderators(
    request, client
):
    current_site = get_current_site(request)

    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
    )

    staff_group = auth.Group.objects.get(name="example_com_staff")
    moderator = Recipe(
        auth.User,
        email="moderator@example.com",
        groups=[staff_group],
    ).make()

    project_data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "blah",
    }

    with login(client):
        response = client.post(
            reverse("onboarding-project"), data=project_data, follow=True
        )
        last_url, status_code = response.redirect_chain[-1]
        assert status_code == 302

        project = projects_models.Project.objects.last()
        assert last_url == reverse("onboarding-summary", args=[project.pk])

    assert moderator.notifications.count() == 1


@pytest.mark.django_db
def test_performing_onboarding_discard_unknown_postal_code(request, client):
    baker.make(home_models.SiteConfiguration, site=get_current_site(request))

    data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
    }

    with login(client):
        response = client.post(reverse("onboarding-project"), data=data)
        assert response.status_code == 302

    project = projects_models.Project.on_site.all()[0]
    assert project.commune is None


#################################################################
# onboarding by an advisor for someone else
#################################################################


# -- set user
@pytest.mark.django_db
def test_create_prefilled_project_set_user_is_not_reachable_without_login(
    request, client
):
    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
    )

    url = reverse("onboarding-prefill-set-user")
    response = client.get(url)

    assert response.status_code == 302
    parsed = urlparse(response.url)
    assert parsed.path == reverse("account_login")


@pytest.mark.django_db
def test_create_prefilled_project_set_user_is_not_reachable_with_simple_login(
    request, client
):
    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
    )

    with login(client):
        response = client.get(reverse("onboarding-prefill-set-user"))

    assert response.status_code == 403


@pytest.mark.django_db
def test_create_prefilled_project_set_user_reachable_by_switchtenders(request, client):
    site = get_current_site(request)
    baker.make(
        home_models.SiteConfiguration,
        site=site,
    )

    with login(client, groups=["example_com_advisor"]):
        response = client.get(reverse("onboarding-prefill-set-user"))

    assert response.status_code == 200


@pytest.mark.django_db
def test_create_prefilled_project_set_user_memorized_in_session(request, client):
    site = get_current_site(request)
    baker.make(
        home_models.SiteConfiguration,
        site=site,
    )

    data = {
        "email": "my@email.com",
        "first_name": "Camille",
        "last_name": "Dupont",
        "phone": "066666666",
        "org_name": "ACME",
        "role": "Ouistiti",
    }

    with login(client, groups=["example_com_advisor"]):
        response = client.post(reverse("onboarding-prefill-set-user"), data)

    assert response.status_code == 302

    assert client.session.get("prefill_set_user", None) is not None


# -- project
@pytest.mark.django_db
def test_create_prefilled_project_is_not_reachable_without_login(request, client):
    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
    )

    url = reverse("onboarding-prefill")
    response = client.get(url)

    assert response.status_code == 302
    parsed = urlparse(response.url)
    assert parsed.path == reverse("account_login")


@pytest.mark.django_db
def test_create_prefilled_project_is_not_reachable_with_simple_login(request, client):
    baker.make(
        home_models.SiteConfiguration,
        site=get_current_site(request),
    )

    with login(client):
        response = client.get(reverse("onboarding-prefill"))

    assert response.status_code == 403


@pytest.mark.django_db
def test_create_prefilled_project_reachable_by_switchtenders(request, client):
    site = get_current_site(request)
    baker.make(
        home_models.SiteConfiguration,
        site=site,
    )

    data = {
        "email": "my@email.com",
        "first_name": "Camille",
        "last_name": "Dupont",
        "phone": "066666666",
        "org_name": "ACME",
        "role": "Ouistiti",
    }

    with login(client, groups=["example_com_advisor"]):
        response = client.post(reverse("onboarding-prefill-set-user"), data)
        assert response.status_code == 302

        response = client.get(reverse("onboarding-prefill"))
        assert response.status_code == 200


@pytest.mark.django_db
def test_create_prefilled_project_without_user_set_redirects(request, client):
    site = get_current_site(request)
    baker.make(
        home_models.SiteConfiguration,
        site=site,
    )

    with login(client, groups=["example_com_advisor"]):
        response = client.get(reverse("onboarding-prefill"), follow=True)
        last_url, status_code = response.redirect_chain[-1]

    assert status_code == 302
    assert last_url == reverse("onboarding-prefill-set-user")


@pytest.mark.django_db
def test_create_prefilled_project_creates_a_new_project(request, client, site_country):
    site = get_current_site(request)
    baker.make(
        geomatics.Commune,
        insee="62044",
        postal="62170",
        admin_unit_1__admin_unit_0__country=site_country,
    )

    user_data = {
        "email": "my@email.com",
        "first_name": "Camille",
        "last_name": "Dupont",
        "phone": "066666666",
        "org_name": "ACME",
        "role": "Ouistiti",
    }

    project_data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "blah",
    }

    with login(client, groups=["example_com_advisor"]) as submitter:
        response = client.post(reverse("onboarding-prefill-set-user"), data=user_data)
        assert response.status_code == 302
        response = client.post(
            reverse("onboarding-prefill"), data=project_data, follow=True
        )
        last_url, status_code = response.redirect_chain[-1]
        assert status_code == 302

    # Project
    project = projects_models.Project.on_site.all()[0]

    assert last_url == reverse("projects-project-detail-overview", args=[project.pk])

    assert project.name == project_data["name"]
    assert project.location == project_data["location"]
    assert project.commune is not None
    assert project.description == project_data["description"]

    assert project.project_sites.current().status == "TO_PROCESS"
    assert project.project_sites.current().is_origin is True

    assert len(project.ro_key) == 32

    # User
    user = auth.User.objects.get(username=user_data["email"])
    owner = project.owner

    assert owner == user

    assert user_data["email"].lower() == owner.email
    assert user_data["email"].lower() == owner.username
    assert user_data["first_name"] == owner.first_name
    assert user_data["last_name"] == owner.last_name
    assert site in owner.profile.sites.all()

    assert submitter in project.switchtenders.all()

    assert submitter == project.submitted_by

    invite = invites_models.Invite.objects.first()
    assert invite.project == project


@pytest.mark.django_db
def test_create_prefilled_project_creates_actions_and_notif(request, client):
    site = get_current_site(request)
    baker.make(
        home_models.SiteConfiguration,
        site=site,
    )
    moderator = baker.make(User)
    assign_perm("moderate_projects", moderator, site)
    baker.make(geomatics.Commune, insee="62044", postal="62170")
    user_data = {
        "email": "my@email.com",
        "first_name": "Camille",
        "last_name": "Dupont",
        "phone": "066666666",
        "org_name": "ACME",
        "role": "Ouistiti",
    }
    project_data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "blah",
    }

    with login(client, groups=["example_com_advisor"]) as submitter:
        response = client.post(reverse("onboarding-prefill-set-user"), data=user_data)
        assert response.status_code == 302
        response = client.post(
            reverse("onboarding-prefill"), data=project_data, follow=True
        )
        last_url, status_code = response.redirect_chain[-1]
        assert status_code == 302

        project = projects_models.Project.on_site.all()[0]
        action = Action.objects.filter(verb=verbs.Project.SUBMITTED_BY_ADVISOR).first()
        assert action.action_object == project
        assert action.actor == submitter

        project = projects_models.Project.on_site.all()[0]
        action = Action.objects.filter(verb=verbs.Project.INVITATION_OWNER).first()
        assert action.action_object == project.owner
        assert action.actor == submitter

        notif = Notification.objects.filter(
            verb=verbs.Project.SUBMITTED_BY_ADVISOR
        ).first()
        assert notif.action_object == project
        assert notif.actor == submitter


@pytest.mark.django_db
def test_prefill_project_with_survey_fills_it(request, client):
    site = get_current_site(request)

    survey = baker.make(survey_models.Survey)

    survey_simple_question = baker.make(
        survey_models.Question, question_set__survey=survey
    )
    survey_qcm_question = baker.make(
        survey_models.Question, question_set__survey=survey
    )
    baker.make(
        survey_models.Choice, question=survey_qcm_question, text="no", value="no"
    )

    baker.make(
        home_models.SiteConfiguration,
        site=site,
        onboarding_questions=[survey_simple_question, survey_qcm_question],
        project_survey=survey,
    )
    user_data = {
        "email": "my@email.com",
        "first_name": "Camille",
        "last_name": "Dupont",
        "phone": "066666666",
        "org_name": "ACME",
        "role": "Ouistiti",
    }

    data = {
        "name": "a project",
        "location": "some place",
        "postcode": "62170",
        "insee": "62044",
        "description": "a description",
        f"q{survey_simple_question.id}-comment": "blah",
        f"q{survey_qcm_question.id}-answer": "no",
    }

    with login(client, groups=["example_com_advisor"]):
        response = client.post(reverse("onboarding-prefill-set-user"), data=user_data)
        assert response.status_code == 302
        response = client.post(reverse("onboarding-project"), data=data)
        assert response.status_code == 302

    project = projects_models.Project.on_site.first()
    assert project

    session = project.survey_session
    assert session


#########################################
# Onboarding: Step3, signin for existing users
#########################################
SIGNIN_PASSWORD = "!correctPassword01"  # noqa: S105


def setup_onboarding_signin(current_site, email_verified):
    baker.make(home_models.SiteConfiguration, site=current_site)
    user = baker.make(auth.User, email="bob@bob.fr", username="bob@bob.fr")
    user.set_password(SIGNIN_PASSWORD)
    user.save()
    if email_verified:
        confirm_mail(user)
    project_creation_request = baker.make(
        projects_models.ProjectCreationRequest,
        project__sites=[current_site],
        email=user.email,
        site=current_site,
    )
    return user, project_creation_request


@pytest.mark.django_db
def test_onboarding_signin_assigns_project_to_user(client, current_site):
    user, project_creation_request = setup_onboarding_signin(
        current_site, email_verified=True
    )
    project = project_creation_request.project

    response = client.post(
        reverse("onboarding-signin"),
        {"login": user.email, "password": SIGNIN_PASSWORD},
    )

    assert response.status_code == 302
    assert response.url == reverse("onboarding-summary", args=(project.pk,))
    project.refresh_from_db()
    assert project.owner == user
    assert not projects_models.ProjectCreationRequest.objects.filter(
        pk=project_creation_request.pk
    ).exists()


@pytest.mark.django_db
def test_onboarding_signin_with_unconfirmed_email_does_not_crash(
    client, current_site, mocker
):
    mocker.patch.object(UVAccountAdapter, "send_mail")
    user, project_creation_request = setup_onboarding_signin(
        current_site, email_verified=False
    )
    project = project_creation_request.project

    response = client.post(
        reverse("onboarding-signin"),
        {"login": user.email, "password": SIGNIN_PASSWORD},
    )

    # allauth asks to confirm the address first so the onboarding process is interrupted
    assert response.status_code == 302
    assert not get_user(client).is_authenticated
    assert not project.members.exists()
    assert projects_models.ProjectCreationRequest.objects.filter(
        pk=project_creation_request.pk
    ).exists()


# eof
