# encoding: utf-8

"""
Tests for survey application

authors: raphael.marvie@beta.gouv.fr, guillaume.libersat@beta.gouv.fr
created: 2021-08-17 12:33:33 CEST
"""

from unittest.mock import ANY
from urllib.parse import parse_qs, urlparse

import django.core.mail
import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from django.conf import settings
from django.contrib import auth
from django.contrib.auth import models as auth_models
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse
from django.utils.module_loading import import_string
from guardian.shortcuts import assign_perm, remove_perm
from model_bakery import baker
from pytest_django.asserts import (
    assertContains,
    assertNotContains,
    assertRedirects,
)
from rest_framework.exceptions import NotFound

from recoco.apps.home import models as home_models
from recoco.apps.home.config import SIGNUP_USER_ID_SESSION_KEY
from recoco.apps.onboarding import models as onboarding_models
from recoco.apps.projects import models as projects_models
from recoco.apps.projects.utils import assign_collaborator
from recoco.utils import assign_site_admin, confirm_mail, login

from .. import utils


@pytest.mark.django_db
def test_visitor_can_access_home_page(client):
    url = reverse("home")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_logged_in_user_can_access_home_page(client):
    url = reverse("home")
    with login(client):
        response = client.get(url)
        assert response.status_code == 200


########################################################################
# utility functions
########################################################################


@pytest.mark.django_db
def test_get_current_site_sender_with_configuration(request):
    current_site = get_current_site(request)

    onboarding = onboarding_models.Onboarding.objects.first()

    site_config = baker.make(
        home_models.SiteConfiguration,
        site=current_site,
        onboarding=onboarding,
    )

    sender = utils.get_current_site_sender()

    assert sender == f"{site_config.sender_name} <{settings.DEFAULT_SENDER_EMAIL}>"


@pytest.mark.django_db
def test_get_current_site_sender_without_configuration(request):
    sender = utils.get_current_site_sender()
    assert sender == settings.DEFAULT_FROM_EMAIL


################################################
# signup with sites
################################################


def _signup_data(email="default@email.fr"):
    return {
        "first_name": "Test",
        "last_name": "test",
        "organization": "test",
        "organization_position": "test",
        "email": email,
        "phone_no": "0303003033",
        "password1": "LowerCaseButWithSpecials12%",
        "password2": "LowerCaseButWithSpecials12%",
    }


@pytest.mark.django_db
def test_create_user_requires_10characters_password(client, request):
    data = {
        **_signup_data(),
        "password1": "123456789",
        "password2": "123456789",
    }
    response = client.post(reverse("account_signup"), data)
    assert response.status_code == 200

    assert auth_models.User.objects.filter(email=data["email"]).count() == 0


@pytest.mark.django_db
def test_create_user_requires_caps_in_password(client, request):
    data = {
        **_signup_data(),
        "password1": "onlylowercase",
        "password2": "onlylowercase",
    }
    response = client.post(reverse("account_signup"), data)
    assert response.status_code == 200

    assert auth_models.User.objects.filter(email=data["email"]).count() == 0


@pytest.mark.django_db
def test_create_user_requires_special_chars_in_password(client, request):
    data = {
        **_signup_data(),
        "password1": "LowerCaseButNoSpecials",
        "password2": "LowerCaseButNoSpecials",
    }
    response = client.post(reverse("account_signup"), data)
    assert response.status_code == 200

    assert auth_models.User.objects.filter(email=data["email"]).count() == 0


@pytest.mark.django_db
def test_create_user_no_similar(client, request):
    data = {
        **_signup_data("jeanmichel@kdkdk.fr"),
        "password1": "Jeanmichel01",
        "password2": "Jeanmichel01",
    }
    response = client.post(reverse("account_signup"), data)
    assert response.status_code == 200

    assert auth_models.User.objects.filter(email=data["email"]).count() == 0


@pytest.mark.django_db
def test_create_user(client, request):
    data = _signup_data()
    response = client.post(reverse("account_signup"), data)
    assert response.status_code == 302

    user = auth_models.User.objects.get(email=data["email"])

    assert len(user.profile.sites.all()) == 1


@pytest.mark.django_db
def test_create_user_assign_current_site_via_allauth(client, request):
    site = get_current_site(request)
    data = _signup_data()
    response = client.post(reverse("account_signup"), data)
    assert response.status_code == 302

    user = auth_models.User.objects.get(email=data["email"])

    assert len(user.profile.sites.all()) == 1
    assert site in user.profile.sites.all()
    assert site in user.profile.organization.sites.all()


@pytest.mark.django_db
def test_signup_existing_user_on_other_site_redirects_to_login(client, current_site):
    other_site = baker.make(Site)
    user = baker.make(auth_models.User, email="existing@example.com")
    confirm_mail(user)
    user.profile.sites.add(other_site)

    response = client.post(reverse("account_signup"), _signup_data(user.email))

    assert response.status_code == 302
    parsed = urlparse(response.url)
    assert parsed.path == reverse("account_login")
    assert parse_qs(parsed.query)["next"] == [reverse("advisor-access-request")]

    # no duplicate account was created, and the user isn't added to the
    # site until their access request is accepted
    assert auth_models.User.objects.filter(email=user.email).count() == 1
    assert current_site not in user.profile.sites.all()


@pytest.mark.django_db
def test_signup_advisor_access_request_existing_user_redirect_to_step2_after_log_in(
    client, current_site
):
    # test redirection after login
    other_site = baker.make(Site)
    baker.make(home_models.SiteConfiguration, site=current_site)
    email = "existing@example.com"
    signup_data = _signup_data("existing@example.com")  # nosec B105
    user = baker.make(auth_models.User, email=email)
    user.set_password(signup_data["password1"])
    user.save()
    confirm_mail(user)
    user.profile.sites.add(other_site)

    response = client.post(reverse("account_signup"), _signup_data(user.email))
    assert response.status_code == 302

    response = client.post(
        response.url,
        {"login": user.email, "password": signup_data["password1"]},
        follow=True,
    )

    last_url, status_code = response.redirect_chain[-1]
    assert status_code == 302
    assert last_url == reverse("advisor-access-request")
    assert client.session[SIGNUP_USER_ID_SESSION_KEY] == user.pk


@pytest.mark.django_db
def test_signup_existing_user_already_on_this_site_does_not_crashes(
    client, current_site
):
    user = baker.make(auth_models.User, email="existing@example.com")
    confirm_mail(user)
    user.profile.sites.add(current_site)
    user.profile.sites.add(baker.make(Site))

    response = client.post(reverse("account_signup"), _signup_data(user.email))
    assert response.status_code == 302

    assert auth_models.User.objects.filter(email=user.email).count() == 1
    assert not home_models.AdvisorAccessRequest.objects.filter(
        user=user, site=current_site
    ).exists()


# sending message to team


@pytest.mark.django_db
def test_user_can_access_contact_form(client):
    with login(client):
        url = reverse("home-contact") + "?next=/"
        response = client.get(url)

        assert b"<form " in response.content


@pytest.mark.django_db
def test_user_can_access_accesiblity_page(client):
    url = reverse("accessibility")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.skip  # quick fix to unlock brevo
@pytest.mark.django_db
def test_non_logged_user_can_send_message_to_team(mocker, client, request):
    site = get_current_site(request)

    site_config = baker.make(home_models.SiteConfiguration, site=site)

    mocker.patch("django.core.mail.send_mail")

    data = {
        "subject": "a subject",
        "content": "some content",
        "name": "john",
        "email": "jdoe@example.com",
    }
    url = reverse("home-contact") + "?next=/"
    response = client.post(url, data=data)

    content = data["content"] + "\n\nfrom: john jdoe@example.com\nsource: "

    django.core.mail.send_mail.assert_called_once_with(
        subject=data["subject"],
        message=content,
        from_email=f"{site_config.sender_name} <{settings.DEFAULT_SENDER_EMAIL}>",
        recipient_list=[site_config.contact_form_recipient],
        fail_silently=True,
    )

    assertRedirects(response, "/")


@pytest.mark.django_db
def test_sending_message_to_team_needs_site_configuration(client):
    with login(client):
        data = {
            "subject": "a subject",
            "content": "some content",
            "name": "john",
            "email": "jdoe@example.com",
        }
        url = reverse("home-contact") + "?next=/"

        with pytest.raises(ImproperlyConfigured):
            client.post(url, data=data)


@pytest.mark.django_db
def test_logged_user_can_send_message_to_team(mocker, client, request):
    site = get_current_site(request)

    site_config = baker.make(home_models.SiteConfiguration, site=site)

    mocker.patch("django.core.mail.send_mail")

    data = {"subject": "a subject", "content": "some content"}
    url = reverse("home-contact") + "?next=/"
    with login(client, is_staff=False) as user:
        response = client.post(url, data=data)

    content = data["content"] + f"\n\nfrom: {user.email}\nsource: "

    django.core.mail.send_mail.assert_called_once_with(
        subject=data["subject"],
        message=content,
        from_email=user.email,
        recipient_list=[site_config.contact_form_recipient],
        fail_silently=True,
    )

    assertRedirects(response, "/")


########################################################################
# Login routing based on user profile
########################################################################
@pytest.mark.django_db
def test_project_owner_is_sent_to_action_page_on_login(request, client, project):
    url = reverse("login-redirect")

    user = baker.make(auth_models.User)
    assign_collaborator(user, project, is_owner=True)

    with login(client, user=user):
        response = client.get(url)

    assert response.status_code == 302
    project_conversation_url = reverse(
        "projects-project-detail-conversations", args=(project.pk,)
    )
    assertRedirects(response, project_conversation_url)


@pytest.mark.django_db
def test_logged_in_user_is_sent_to_home_on_login(client):
    url = reverse("login-redirect")
    with login(client):
        response = client.get(url)
    assert response.status_code == 302
    assertRedirects(response, "/")


@pytest.mark.django_db
def test_switchtender_is_sent_to_project_list_on_login(client):
    url = reverse("login-redirect")
    with login(client, groups=["example_com_advisor"]):
        response = client.get(url)
    assert response.status_code == 302
    list_url = reverse("projects-project-list")
    assert response.url == list_url


########################################################################
# Statistics
########################################################################


@pytest.mark.django_db
def test_user_can_access_stats(client):
    url = reverse("statistics")
    response = client.get(url)
    assert response.status_code == 200


#######################################################################
# Static pages
#######################################################################


@pytest.mark.django_db
def test_user_can_access_methodology(client):
    url = reverse("methodology")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_user_can_access_whoweare(client):
    url = reverse("whoweare")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_user_can_access_followus(client):
    url = reverse("followus")
    response = client.get(url)
    assert response.status_code == 200


@pytest.mark.django_db
def test_user_can_access_terms_of_use(client):
    url = reverse("termsofuse")
    response = client.get(url)
    assert response.status_code == 200


#######################################################################
# Legal pages fed by the site configuration
#######################################################################


@pytest.mark.django_db
def test_legals_page_uses_default_values_without_site_configuration(client):
    url = reverse("legals")
    response = client.get(url)

    assert response.status_code == 200
    assertContains(
        response,
        "Le Centre d’études et d’expertise sur les risques, l’environnement, la mobilité et l’aménagement (CEREMA)",
    )
    assertContains(
        response,
        "Cité des mobilités – 25 avenue François Mitterrand – CS 92803 69674 Bron Cedex",
    )


@pytest.mark.django_db
def test_legals_page_uses_site_configuration_values(client, current_site):
    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
        legal_owner="Communauté de communes du Test",
        legal_address="1 rue de la Mairie, 75000 Paris",
        legal_owner_name="Jane Doe, directrice générale",
        legal_phone_no="+33123456789",
    )

    url = reverse("legals")
    response = client.get(url)

    assert response.status_code == 200
    assertContains(response, "Communauté de communes du Test")
    assertContains(response, "1 rue de la Mairie, 75000 Paris")
    assertContains(response, "Jane Doe, directrice générale")
    assertContains(response, "01 23 45 67 89")


@pytest.mark.django_db
def test_privacy_page_uses_default_values_without_site_configuration(client):
    url = reverse("privacy")
    response = client.get(url)

    assert response.status_code == 200
    assertContains(response, "est un service numérique porté par CEREMA")
    assertContains(
        response,
        "principalement, le suivi et l’accompagnement des demandeurs dans leurs projets",
    )


@pytest.mark.django_db
def test_privacy_page_uses_site_configuration_values(client, current_site):
    baker.make(
        home_models.SiteConfiguration,
        site=current_site,
        legal_owner="Communauté de communes du Test",
        legal_owner_name="Jane Doe, directrice générale",
        contact_form_recipient="contact@example.org",
        dpo_contact_email="dpo@example.org",
        gdpr_purposes="Suivre les demandes déposées par les collectivités",
    )

    url = reverse("privacy")
    response = client.get(url)

    assert response.status_code == 200
    assertContains(
        response,
        "est un service numérique porté par Communauté de communes du Test",
    )
    assertContains(response, "représentée par Jane Doe, directrice générale")
    assertContains(response, "Suivre les demandes déposées par les collectivités")
    assertContains(response, 'href="mailto:contact@example.org"')
    assertContains(response, 'href="mailto:dpo@example.org"')
    assertNotContains(
        response,
        "principalement, le suivi et l’accompagnement des demandeurs dans leurs projets",
    )


################################################################
# guardian
################################################################


@pytest.mark.django_db
def test_guardian_supports_assign_for_user_with_site_framework(
    client, request, project
):
    """Test usage of assign_perm for User"""
    user = baker.make(auth_models.User)

    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    with settings.SITE_ID.override(site1.pk):
        perm = assign_perm("add_project", user, project)
        assert perm.site == get_current_site(request)

        user_has_perm = user.has_perm("projects.add_project", project)
        assert user_has_perm is True

    with settings.SITE_ID.override(site2.pk):
        user_has_perm = user.has_perm("projects.add_project", project)
        assert user_has_perm is False


@pytest.mark.django_db
def test_guardian_supports_assign_for_group_with_site_framework(
    client, request, project
):
    """Test usage of assign_perm for Group"""
    group = baker.make(auth_models.Group)
    user = baker.make(auth_models.User, groups=[group])

    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    with settings.SITE_ID.override(site1.pk):
        group_perm = assign_perm("add_project", group, project)
        assert group_perm.site == get_current_site(request)

        user_has_perm = user.has_perm("projects.add_project", project)
        assert user_has_perm is True

    with settings.SITE_ID.override(site2.pk):
        user_has_perm = user.has_perm("projects.add_project", project)
        assert user_has_perm is False


@pytest.mark.django_db
def test_guardian_supports_bulk_assign_users_with_site_framework(
    client, request, project
):
    baker.make(auth_models.User)
    baker.make(auth_models.User)

    users = auth_models.User.objects.all()
    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    with settings.SITE_ID.override(site1.pk):
        perms = assign_perm("add_project", users, project)
        for perm in perms:
            assert perm.site == get_current_site(request)

        for user in users.all():
            assert user.has_perm("projects.add_project", project)

    with settings.SITE_ID.override(site2.pk):
        for user in users.all():
            assert not user.has_perm("projects.add_project", project)


@pytest.mark.django_db
def test_guardian_supports_bulk_assign_groups_with_site_framework(
    client, request, project
):
    baker.make(auth_models.Group)
    baker.make(auth_models.Group)

    groups = auth_models.Group.objects.all()

    site1 = baker.make(Site, pk=1)

    with settings.SITE_ID.override(site1.pk):
        perms = assign_perm("add_project", groups, project)
        for perm in perms:
            assert perm.site == get_current_site(request)


@pytest.mark.django_db
def test_guardian_supports_assigning_perms_to_two_different_sites(
    client, request, project
):
    user = baker.make(auth_models.User)

    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    with settings.SITE_ID.override(site1.pk):
        assign_perm("add_project", user, project)

    with settings.SITE_ID.override(site2.pk):
        assign_perm("add_project", user, project)


@pytest.mark.django_db
def test_guardian_supports_remove_perm_with_site_framework(client, request, project):
    user = baker.make(auth_models.User)

    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    with settings.SITE_ID.override(site1.pk):
        assign_perm("add_project", user, project)

    with settings.SITE_ID.override(site2.pk):
        assign_perm("add_project", user, project)

    with settings.SITE_ID.override(site1.pk):
        remove_perm("add_project", user, project)
        assert not user.has_perm("add_project", project)

    with settings.SITE_ID.override(site2.pk):
        assert user.has_perm("add_project", project)


@pytest.mark.django_db
def test_guardian_supports_remove_bulk_perm_for_user_with_site_framework(
    client, request, make_project
):
    current_site = get_current_site(request)
    user = baker.make(auth_models.User)

    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    _ = make_project(site=current_site)
    _ = make_project(site=current_site)

    projects = projects_models.Project.objects.all()

    with settings.SITE_ID.override(site1.pk):
        assign_perm("add_project", user, projects)

    with settings.SITE_ID.override(site2.pk):
        assign_perm("add_project", user, projects)

    with settings.SITE_ID.override(site1.pk):
        remove_perm("add_project", user, projects)
        for project in projects:
            assert not user.has_perm("add_project", project)

    with settings.SITE_ID.override(site2.pk):
        for project in projects:
            assert user.has_perm("add_project", project)


@pytest.mark.django_db
def test_guardian_supports_remove_bulk_perm_for_group_with_site_framework(
    client, request, make_project
):
    site = get_current_site(request)

    group = baker.make(auth_models.Group)
    user = baker.make(auth_models.User, groups=[group])
    _ = make_project(site=site)
    _ = make_project(site=site)

    site1 = baker.make(Site, pk=1)
    site2 = baker.make(Site, pk=2)

    projects = projects_models.Project.objects.all()

    with settings.SITE_ID.override(site1.pk):
        assign_perm("add_project", group, projects)

    with settings.SITE_ID.override(site2.pk):
        assign_perm("add_project", group, projects)

    with settings.SITE_ID.override(site1.pk):
        remove_perm("add_project", group, projects)
        for project in projects:
            assert not user.has_perm("add_project", project)

    with settings.SITE_ID.override(site2.pk):
        for project in projects:
            assert user.has_perm("add_project", project)


@pytest.mark.django_db
def test_make_new_site_fails_for_existing_domain(client):
    before = home_models.SiteConfiguration.objects.count()

    with pytest.raises(Exception) as excinfo:
        utils.make_new_site(
            "Example",
            "example.com",
            "Sender",
            "contact@example.com",
            "36 green street 75000 Paris",
        )

    assert str(excinfo.value) == "The domain example.com already used"
    assert home_models.SiteConfiguration.objects.count() == before


@pytest.mark.django_db
def test_make_new_site(client):
    site = utils.make_new_site(
        "New example",
        "new-example.com",
        "Sender",
        "contact@example.com",
        "36 green street 75000 Paris",
    )

    assert site
    assert home_models.SiteConfiguration.objects.filter(site=site).count() == 1

    for name in (
        "new_example_com_staff",
        "new_example_com_advisor",
        "new_example_com_admin",
    ):
        assert auth_models.Group.objects.get(name=name)


@pytest.mark.django_db
def test_403_sesame_other_user(client, current_site, project_ready):
    sesame_user = baker.make(auth_models.User)
    project_ready.members.add(sesame_user)
    url = reverse("projects-project-detail-overview", args=[project_ready.pk])
    with login(client) as logged_in_user:
        response = client.get(url)
        assert response.status_code == 403
        assert logged_in_user.email in str(
            response.content
        )  # no assertContains because it requires a success status_code


@pytest.mark.django_db
def test_404_on_api_is_drf_response_for_logged_in_user(client, current_site):
    with login(client):
        response = client.get("/api/challenges/")

    assert response.status_code == 404
    assert response.data == {"detail": NotFound.default_detail}


@pytest.mark.django_db
def test_404_on_api_without_trailing_slash_redirects(client, current_site):
    with login(client):
        response = client.get("/api/challenges/definitions/survey")

    assert response.status_code == 301
    assert response.url == "/api/challenges/definitions/survey/"


@pytest.mark.django_db
def test_404_outside_api_renders_404_page(client, current_site):
    with login(client):
        response = client.get("/does-not-exist/")

    assert response.status_code == 404
    assert "404.html" in [t.name for t in response.templates]


@pytest.mark.django_db
def test_admin_cannot_have_code(client, mocker, current_site):
    mocker.patch(settings.ACCOUNT_ADAPTER + ".send_mail")
    admin = baker.make(auth_models.User, email="admin@email.fr")
    assign_site_admin(current_site, admin)

    url = reverse("account_request_login_code")
    data = {"email": admin.email}
    response = client.post(url, data)
    assert response.status_code == 302

    adapter = import_string(settings.ACCOUNT_ADAPTER)
    adapter.send_mail.assert_called_with(
        "home/email/no_login_by_code_staff", admin.email, ANY
    )


@pytest.mark.django_db
def test_unkown_user_ask_code_no_fail(client, mocker):
    mocker.patch(settings.ACCOUNT_ADAPTER + ".send_mail")

    url = reverse("account_request_login_code")
    email = "unkwnon@email.fr"
    data = {"email": email}
    response = client.post(url, data)
    assert response.status_code == 302

    adapter = import_string(settings.ACCOUNT_ADAPTER)
    adapter.send_mail.assert_called_with("account/email/unknown_account", email, ANY)


@pytest.mark.django_db
def test_login_with_code_validates_email(client, mocker):
    mocker.patch(settings.ACCOUNT_ADAPTER + ".send_mail")
    user_not_validated = baker.make(auth_models.User, email="not-validated@email.fr")
    assert not EmailAddress.objects.filter(
        email=user_not_validated.email, verified=True
    ).exists()

    url = reverse("account_request_login_code")
    email = "not-validated@email.fr"
    data = {"email": email}
    response = client.post(url, data)
    assert response.status_code == 302

    adapter = import_string(settings.ACCOUNT_ADAPTER)
    adapter.send_mail.assert_called_with(
        "account/email/login_code", user_not_validated.email, ANY
    )
    code = adapter.send_mail.call_args.args[2]["code"]
    client.post(response.url, {"code": code})
    assert EmailAddress.objects.filter(
        email=user_not_validated.email, verified=True
    ).exists()


@pytest.mark.django_db
def test_login_with_code_invalidates_password_set_before_email_was_verified(
    client, mocker
):
    """Account pre-hijacking: someone signs up with another person's address and
    a password, without verifying it. When the real owner later logs in by code,
    the squatter's password must stop working."""
    mocker.patch(settings.ACCOUNT_ADAPTER + ".send_mail")
    email = "squatted@email.fr"
    password = "SquatterPassword12%"  # noqa: S105

    # squatter signup
    squatted = baker.make(auth_models.User, email=email, username=email)
    squatted.set_password(password)
    squatted.save()
    EmailAddress.objects.create(
        user=squatted, email=email, primary=True, verified=False
    )

    # owner login by code
    response = client.post(reverse("account_request_login_code"), {"email": email})
    adapter = import_string(settings.ACCOUNT_ADAPTER)
    code = adapter.send_mail.call_args.args[2]["code"]
    client.post(response.url, {"code": code})

    assert EmailAddress.objects.get(user=squatted, email=email).verified
    squatted.refresh_from_db()
    assert not squatted.has_usable_password()
    # the mailbox owner's own session survives the password change
    assert auth.get_user(client) == squatted


################################################################
# 2fa config
################################################################


@pytest.mark.django_db
def test_sensitive_two_fa_mode_field_cant_select_none(client):
    user = baker.make(auth_models.User)
    user.profile.requires_2fa = True
    user.profile.save()

    url = reverse("mfa_index")
    with login(client, user=user):
        response = client.get(url)
        choices = response.context_data.get("form").fields.get("two_fa_mode").choices
        assert "none" not in (value for value, _ in choices)


@pytest.mark.django_db
def test_disabled_two_fa_mode_sensitive_default_by_code(client):
    user = baker.make(auth_models.User)
    user.profile.requires_2fa = True
    user.profile.login_with_code = False
    user.profile.save()

    url = reverse("mfa_index")
    data = {"two_fa_mode": "none"}
    with login(client, user=user):
        response = client.post(url, data)
        assert not response.context_data.get("form").is_valid()
    user.profile.refresh_from_db()
    assert user.profile.login_with_code


@pytest.mark.django_db
def test_setting_none_removes_login_with_email(client):
    user = baker.make(auth_models.User)
    user.profile.requires_2fa = False
    user.profile.login_with_code = True
    user.profile.save()

    url = reverse("mfa_index")
    data = {"two_fa_mode": "none"}
    with login(client, user=user):
        response = client.post(url, data)
        assert response.context_data.get("form").is_valid()
    user.profile.refresh_from_db()
    assert not user.profile.login_with_code


@pytest.mark.django_db
def test_setting_no_2fa_removes_totp(client):
    user = baker.make(auth_models.User)
    user.profile.requires_2fa = False
    user.profile.login_with_code = False
    user.profile.save()
    baker.make(Authenticator, type="totp", user_id=user.id)

    url = reverse("mfa_index")
    data = {"two_fa_mode": "none"}
    disable_totp_url = reverse("mfa_deactivate_totp")
    with login(client, user=user):
        response = client.post(url, data, follow=True)
        last_url, _ = response.redirect_chain[-1]
        parsed_url = urlparse(last_url)
        assert parsed_url.path == reverse("account_reauthenticate")
        next_url = parse_qs(parsed_url.query)["next"][0]
        assert next_url == disable_totp_url


@pytest.mark.django_db
def test_setting_totp_activates_totp(client):
    user = baker.make(auth_models.User)
    user.profile.requires_2fa = False
    user.profile.login_with_code = False
    user.profile.save()

    url = reverse("mfa_index")
    data = {"two_fa_mode": "totp"}
    activate_totp_url = reverse("mfa_activate_totp")
    with login(client, user=user):
        response = client.post(url, data, follow=True)
        last_url, _ = response.redirect_chain[-1]
        parsed_url = urlparse(last_url)
        assert parsed_url.path == reverse("account_reauthenticate")
        next_url = parse_qs(parsed_url.query)["next"][0]
        assert next_url == activate_totp_url


# eof
