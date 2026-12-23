from datetime import datetime

import django.core.mail
import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import models as auth_models
from django.contrib.sites import models as site_models
from django.contrib.sites.shortcuts import get_current_site
from django.urls import reverse
from guardian.shortcuts import assign_perm
from model_bakery import baker
from pytest_django.asserts import assertContains, assertNotContains

from recoco.apps.addressbook import models as addressbook_models
from recoco.apps.api_keys.models import ServiceAPIKey
from recoco.apps.geomatics import models as geomatics
from recoco.apps.home.adapters import UVAccountAdapter
from recoco.apps.home.utils import deactivate_user
from recoco.apps.reminders import models as reminders_models
from recoco.utils import confirm_mail, get_group_for_site, login

########################################################################
# users list
########################################################################


@pytest.mark.django_db
def test_crm_user_list_not_available_for_non_staff(client):
    url = reverse("crm-user-list")
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_list_contains_site_users(request, client):
    site = get_current_site(request)

    staff = baker.make(auth_models.User)
    staff.profile.sites.add(site)
    gstaff = auth_models.Group.objects.get(name="example_com_staff")
    staff.groups.add(gstaff)

    advisor = baker.make(auth_models.User)
    advisor.profile.sites.add(site)
    gadvisor = auth_models.Group.objects.get(name="example_com_advisor")
    advisor.groups.add(gadvisor)

    a_user = baker.make(auth_models.User)
    a_user.profile.sites.add(site)

    other = baker.make(auth_models.User)

    url = reverse("crm-user-list")

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    for user in [staff, advisor, a_user]:
        expected = reverse("crm-user-details", args=[user.id])
        assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[other.id])
    assertNotContains(response, unexpected)


@pytest.mark.django_db
def test_crm_user_list_contains_verified_user_data(request, client, current_site):
    confirmed_user = baker.make(auth_models.User)
    confirmed_user.profile.sites.add(current_site)
    confirm_mail(confirmed_user)

    not_confirmed_user = baker.make(auth_models.User)
    not_confirmed_user.profile.sites.add(current_site)

    url = reverse("crm-user-list")

    with login(client) as user:
        assign_perm("use_crm", user, current_site)
        response = client.get(url)

    assert response.status_code == 200

    users = response.context["users"].qs
    assert users.get(pk=confirmed_user.pk).profile.email_validated
    assert not users.get(pk=not_confirmed_user.pk).profile.email_validated


@pytest.mark.django_db
def test_crm_user_list_filters_only_selected_user(request, client):
    site = get_current_site(request)

    expected = baker.make(auth_models.User)
    expected.profile.sites.add(site)

    unexpected = baker.make(auth_models.User)
    unexpected.profile.sites.add(site)

    url = reverse("crm-user-list") + f"?username={expected.username}"

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    expected = reverse("crm-user-details", args=[expected.id])
    assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[unexpected.id])
    assertNotContains(response, unexpected)


@pytest.mark.django_db
def test_crm_user_list_filters_only_user_matching_partial(request, client):
    site = get_current_site(request)

    expected = baker.make(auth_models.User, username="doe@example.com")
    expected.profile.sites.add(site)

    unexpected = baker.make(auth_models.User, username="smith@example.com")
    unexpected.profile.sites.add(site)

    url = reverse("crm-user-list") + "?username=doe"

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    expected = reverse("crm-user-details", args=[expected.id])
    assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[unexpected.id])
    assertNotContains(response, unexpected)


@pytest.mark.django_db
def test_crm_user_list_filters_only_inactive_user(request, client):
    site = get_current_site(request)

    active = baker.make(auth_models.User, is_active=True)
    active.profile.sites.add(site)

    inactive = baker.make(auth_models.User, is_active=False)
    inactive.profile.sites.add(site)

    url = reverse("crm-user-list") + "?inactive=true"

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    expected = reverse("crm-user-details", args=[inactive.id])
    assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[active.id])
    assertNotContains(response, unexpected)


@pytest.mark.django_db
def test_crm_user_list_filters_only_selected_role(request, client):
    site = get_current_site(request)

    staff = baker.make(auth_models.User)
    staff.profile.sites.add(site)
    gstaff = auth_models.Group.objects.get(name="example_com_staff")
    staff.groups.add(gstaff)

    advisor = baker.make(auth_models.User)
    advisor.profile.sites.add(site)
    gadvisor = auth_models.Group.objects.get(name="example_com_advisor")
    advisor.groups.add(gadvisor)

    a_user = baker.make(auth_models.User)
    a_user.profile.sites.add(site)

    url = reverse("crm-user-list") + "?role=2"  # role 2 is staff

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    expected = reverse("crm-user-details", args=[staff.id])
    assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[advisor.id])
    assertNotContains(response, unexpected)

    unexpected = reverse("crm-user-details", args=[a_user.id])
    assertNotContains(response, unexpected)


@pytest.mark.django_db
def test_crm_user_list_filters_on_other_role(request, client):
    site = get_current_site(request)

    staff = baker.make(auth_models.User)
    staff.profile.sites.add(site)
    gstaff = auth_models.Group.objects.get(name="example_com_staff")
    staff.groups.add(gstaff)

    advisor = baker.make(auth_models.User)
    advisor.profile.sites.add(site)
    gadvisor = auth_models.Group.objects.get(name="example_com_advisor")
    advisor.groups.add(gadvisor)

    a_user = baker.make(auth_models.User)
    a_user.profile.sites.add(site)

    url = reverse("crm-user-list") + "?role=4"  # role 4 is other

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    expected = reverse("crm-user-details", args=[a_user.id])
    assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[advisor.id])
    assertNotContains(response, unexpected)

    unexpected = reverse("crm-user-details", args=[staff.id])
    assertNotContains(response, unexpected)


@pytest.mark.django_db
def test_crm_user_list_filters_on_departments(request, client, site_country):
    site = get_current_site(request)

    dpt_nord = baker.make(
        geomatics.AdministrativeUnit1,
        code="59",
        name="Nord",
        admin_unit_0__country=site_country,
    )
    dpt_allier = baker.make(
        geomatics.AdministrativeUnit1,
        code="03",
        name="Allier",
        admin_unit_0__country=site_country,
    )

    user_a = baker.make(auth_models.User)
    user_a.profile.sites.add(site)
    user_a.profile.admin_units_1.add(dpt_allier)

    user_b = baker.make(auth_models.User)
    user_b.profile.sites.add(site)
    user_b.profile.admin_units_1.add(dpt_nord)

    url = reverse("crm-user-list") + "?admin_units_1=59"

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    expected = reverse("crm-user-details", args=[user_b.id])
    assertContains(response, expected)

    unexpected = reverse("crm-user-details", args=[user_a.id])
    assertNotContains(response, unexpected)


########################################################################
# details
########################################################################


@pytest.mark.django_db
def test_crm_user_details_not_available_for_staff_other_site(request, client):
    other_site = baker.make(site_models.Site)
    user = baker.make(auth_models.User)
    user.profile.sites.add(other_site)

    url = reverse("crm-user-details", args=[user.pk])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_crm_user_details_available_for_staff(request, client):
    site = get_current_site(request)
    user = baker.make(auth_models.User)
    user.profile.sites.add(site)

    url = reverse("crm-user-details", args=[user.pk])
    with login(client, groups=["example_com_staff"]):
        response = client.get(url)

    assert response.status_code == 200


########################################################################
# update user / profile information
########################################################################


@pytest.mark.django_db
def test_crm_user_update_not_available_for_non_staff(request, client):
    site = get_current_site(request)
    user = baker.make(auth_models.User)
    user.profile.sites.add(site)

    url = reverse("crm-user-update", args=[user.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_update_not_available_for_staff_other_site(request, client):
    site = get_current_site(request)
    other_site = baker.make(site_models.Site)
    user = baker.make(auth_models.User)
    user.profile.sites.add(other_site)

    url = reverse("crm-user-update", args=[user.id])
    with login(client) as staff_user:
        assign_perm("use_crm", staff_user, site)
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_crm_user_update_available_for_staff(request, client):
    site = get_current_site(request)
    user = baker.make(auth_models.User)
    user.profile.sites.add(site)
    url = reverse("crm-user-update", args=[user.id])
    with login(client) as staff_user:
        assign_perm("use_crm", staff_user, site)
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_crm_user_update_profile_information(request, client):
    site = get_current_site(request)

    organization = baker.make(addressbook_models.Organization)

    end_user = baker.make(auth_models.User, username="johndoe@example.org")
    end_user.profile.sites.add(site)

    profile = end_user.profile

    url = reverse("crm-user-update", args=[end_user.id])
    data = {
        "username": end_user.username,
        "first_name": "John",
        "last_name": "DOE",
        "phone_no": "01 23 45 67 89",
        "organization": organization.id,
        "organization_position": "staff",
    }

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url, data=data)

    assert response.status_code == 302

    # user data is updated
    end_user.refresh_from_db()

    assert end_user.username == end_user.username
    assert end_user.first_name == data["first_name"]
    assert end_user.last_name == data["last_name"]

    # profile is updated
    profile.refresh_from_db()

    assert profile.phone_no == data["phone_no"]
    assert profile.organization == organization
    assert profile.organization_position == data["organization_position"]

    # no email address update
    assert len(django.core.mail.outbox) == 0


@pytest.mark.django_db
def test_crm_user_update_profile_information_and_email_address(request, client, mocker):
    site = get_current_site(request)
    spy_adapter = mocker.spy(UVAccountAdapter, "get_email_confirmation_url")

    organization = baker.make(addressbook_models.Organization)

    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)
    profile = end_user.profile

    url = reverse("crm-user-update", args=[end_user.id])
    data = {
        "username": "johndoe@example.org",
        "first_name": "John",
        "last_name": "DOE",
        "phone_no": "01 23 45 67 89",
        "organization": organization.id,
        "organization_position": "staff",
    }

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url, data=data)

    assert response.status_code == 302

    # user data is updated
    end_user.refresh_from_db()

    assert end_user.username == data["username"]
    assert end_user.email == data["username"]
    assert end_user.first_name == data["first_name"]
    assert end_user.last_name == data["last_name"]

    email_address = EmailAddress.objects.get(user=end_user)
    assert email_address.email == data["username"]
    assert email_address.verified is False

    # profile is updated
    profile.refresh_from_db()

    assert profile.phone_no == data["phone_no"]
    assert profile.organization == organization
    assert profile.organization_position == data["organization_position"]

    # the confirmation email has been sent
    assert len(django.core.mail.outbox) == 1
    assert "Confirmez votre adresse email" in django.core.mail.outbox[0].subject

    confirm_email_url = spy_adapter.spy_return
    response = client.get(confirm_email_url, follow=True)
    last_url, status_code = response.redirect_chain[-1]
    assert last_url == "/"


@pytest.mark.django_db
def test_crm_user_update_cant_update_disabled_user(request, client):
    site = get_current_site(request)

    organization = baker.make(addressbook_models.Organization)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)
    profile = end_user.profile
    profile.deleted = datetime(2022, 12, 12)
    profile.save()

    url = reverse("crm-user-update", args=[end_user.id])
    data = {
        "username": "johndoe@example.org",
        "first_name": "John",
        "last_name": "DOE",
        "phone_no": "01 23 45 67 89",
        "organization": organization.id,
        "organization_position": "staff",
    }

    with login(client) as user:
        assign_perm("use_crm", user, site)
        client.post(url, data=data)

    # user data is updated
    end_user.refresh_from_db()

    assert end_user.username != data["username"]
    assert end_user.email != data["username"]
    assert end_user.first_name != data["first_name"]
    assert end_user.last_name != data["last_name"]

    # profile is updated
    profile.refresh_from_db()

    assert profile.phone_no != data["phone_no"]
    assert profile.organization != organization
    assert profile.organization_position != data["organization_position"]

    # the confirmation email has been sent
    assert len(django.core.mail.outbox) == 0


@pytest.mark.django_db
def test_crm_user_update_profile_information_with_email_address_exists(request, client):
    site = get_current_site(request)

    # an other user already used the new email address
    other_user = baker.make(auth_models.User, email="johndoe@example.org")
    other_user.profile.sites.add(site)

    organization = baker.make(addressbook_models.Organization)
    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)
    profile = end_user.profile

    url = reverse("crm-user-update", args=[end_user.id])
    data = {
        "username": "johndoe@example.org",
        "first_name": "John",
        "last_name": "DOE",
        "phone_no": "01 23 45 67 89",
        "organization": organization.id,
        "organization_position": "staff",
    }

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url, data=data)

    assert response.status_code == 200
    assertContains(response, "utilise déjà cette adresse email")
    expected = reverse("crm-user-details", args=[other_user.id])
    assertContains(response, expected)

    # user data is not updated
    end_user.refresh_from_db()

    assert end_user.username != data["username"]
    assert end_user.email != data["username"]
    assert end_user.first_name != data["first_name"]
    assert end_user.last_name != data["last_name"]

    # profile is not updated
    profile.refresh_from_db()

    assert profile.phone_no != data["phone_no"]
    assert profile.organization != organization
    assert profile.organization_position != data["organization_position"]

    # no email address update
    assert len(django.core.mail.outbox) == 0


@pytest.mark.django_db
def test_crm_user_update_profile_information_with_email_address_exists_other_site(
    request, client
):
    site = get_current_site(request)
    other_site = baker.make(site_models.Site)

    email_test = "johndoe@example.org"

    # an other user already used the new email address
    other_user = baker.make(auth_models.User, email=email_test)
    other_user.profile.sites.add(other_site)

    organization = baker.make(addressbook_models.Organization)
    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)
    profile = end_user.profile

    url = reverse("crm-user-update", args=[end_user.id])
    data = {
        "username": email_test,
        "first_name": "John",
        "last_name": "DOE",
        "phone_no": "01 23 45 67 89",
        "organization": organization.id,
        "organization_position": "staff",
    }

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url, data=data)

    assert response.status_code == 200
    assertContains(response, "adresse email est déjà utilisée.")
    expected = reverse("crm-user-details", args=[other_user.id])
    assertNotContains(response, expected)

    # user data is not updated
    end_user.refresh_from_db()
    assert end_user.username != data["username"]
    assert end_user.email != data["username"]
    assert end_user.first_name != data["first_name"]
    assert end_user.last_name != data["last_name"]

    # profile is not updated
    profile.refresh_from_db()
    assert profile.phone_no != data["phone_no"]
    assert profile.organization != organization
    assert profile.organization_position != data["organization_position"]

    # no email address update
    assert len(django.core.mail.outbox) == 0


########################################################################
# user deactivation
########################################################################


@pytest.mark.django_db
def test_crm_user_deactivate_page_requires_permission(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-deactivate", args=[end_user.id])

    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_deactivate_page_with_permission(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-deactivate", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_crm_user_deactivate_processing(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=True)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-deactivate", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url)

    assert response.status_code == 302

    # user data is updated
    end_user.refresh_from_db()
    assert end_user.is_active is False
    assert end_user.profile.deleted is None
    assert end_user.profile.disabled is not None


########################################################################
# user reactivation
########################################################################


@pytest.mark.django_db
def test_crm_user_reactivate_page_requires_permission(request, client):
    end_user = baker.make(auth_models.User, is_active=False)

    url = reverse("crm-user-reactivate", args=[end_user.id])

    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_reactivate_page_with_permission(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-reactivate", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_crm_user_reactivate_processing(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-reactivate", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url)

    assert response.status_code == 302

    # user data is updated
    end_user.refresh_from_db()
    assert end_user.is_active is True
    assert end_user.profile.disabled is None


@pytest.mark.django_db
def test_crm_user_reactivate_only_active(request, client):
    site = get_current_site(request)

    disabled = datetime(2025, 9, 12)
    deleted = datetime(2026, 1, 16)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)
    end_user.profile.disabled = disabled
    end_user.profile.deleted = deleted
    end_user.profile.save()

    url = reverse("crm-user-reactivate", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url)

    assert response.status_code == 400

    # user data is updated
    end_user.refresh_from_db()
    assert end_user.is_active is False
    assert end_user.profile.disabled is not None
    assert end_user.profile.deleted is not None


########################################################################
# user set advisor status
########################################################################


@pytest.mark.django_db
def test_crm_user_set_advisor_page_requires_permission(request, client):
    site = get_current_site(request)
    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-set-advisor", args=[end_user.id])

    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_set_advisor_page_with_permission(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-set-advisor", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_crm_user_set_advisor_processing(request, client, site_country):
    site = get_current_site(request)

    departments = baker.make(
        geomatics.AdministrativeUnit1, _quantity=4, admin_unit_0__country=site_country
    )

    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-set-advisor", args=[end_user.id])

    selected = [d.code for d in departments[1:3]]
    data = {"admin_units_1": selected}

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url, data=data)

    assert response.status_code == 302

    # user data is updated
    end_user.refresh_from_db()

    group = get_group_for_site("advisor", site)
    assert group in end_user.groups.all()

    user_dpts = (d.code for d in end_user.profile.admin_units_1.all())
    assert set(user_dpts) == set(selected)


########################################################################
# user unset advisor status
########################################################################


@pytest.mark.django_db
def test_crm_user_unset_advisor_page_requires_permission(request, client):
    site = get_current_site(request)
    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-unset-advisor", args=[end_user.id])

    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_unset_advisor_page_with_permission(request, client):
    site = get_current_site(request)

    end_user = baker.make(auth_models.User, is_active=False)
    end_user.profile.sites.add(site)

    url = reverse("crm-user-unset-advisor", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200


@pytest.mark.django_db
def test_crm_user_set_advisor_keeps_units_of_other_country(
    request, client, site_country
):
    site = get_current_site(request)

    be_department = baker.make(
        geomatics.AdministrativeUnit1,
        code="01",
        admin_unit_0__country=baker.make(geomatics.Country, code="BE"),
    )
    department = baker.make(
        geomatics.AdministrativeUnit1, code="02", admin_unit_0__country=site_country
    )

    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)
    end_user.profile.admin_units_1.add(be_department)

    url = reverse("crm-user-set-advisor", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url, data={"admin_units_1": ["02"]})

    assert response.status_code == 302
    assert set(end_user.profile.admin_units_1.all()) == {be_department, department}


@pytest.mark.django_db
def test_crm_user_unset_advisor_processing(request, client, site_country):
    site = get_current_site(request)

    departments = baker.make(
        geomatics.AdministrativeUnit1, _quantity=2, admin_unit_0__country=site_country
    )

    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)
    end_user.profile.admin_units_1.set(departments)
    group = get_group_for_site("advisor", site)
    end_user.groups.add(group)

    url = reverse("crm-user-unset-advisor", args=[end_user.id])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(url)

    assert response.status_code == 302

    # user data is updated
    end_user.refresh_from_db()

    assert end_user.groups.count() == 0

    assert end_user.profile.admin_units_1.count() == 0


########################################################################
# user notifications
########################################################################


@pytest.mark.django_db
def test_crm_user_notification_not_accessible_wo_perm(request, client):
    site = get_current_site(request)

    o = baker.make(auth_models.User)
    o.profile.sites.add(site)

    url = reverse("crm-user-notifications", args=[o.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_notification_not_accessible_other_site(request, client):
    site = get_current_site(request)
    other = baker.make(site_models.Site)
    o = baker.make(auth_models.User)
    o.profile.sites.add(other)

    url = reverse("crm-user-notifications", args=[o.id])
    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_crm_user_notification_accessible_w_perm(request, client):
    site = get_current_site(request)
    # other = baker.make(site_models.Site)

    o = baker.make(auth_models.User)
    o.profile.sites.add(site)

    # on_site = baker.make(
    #     notifications_models.Notification, site=site, recipient=o, emailed=True
    # )
    # other_site = baker.make(
    #     notifications_models.Notification, site=other, recipient=o, emailed=True
    # )
    # other_user = baker.make(
    #     notifications_models.Notification, site=site, emailed=True
    # )

    url = reverse("crm-user-notifications", args=[o.id])
    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    # assertContains(response, on_site.verb[:16])
    # assertNotContains(response, other_site.verb[:16])
    # assertNotContains(response, other_user.verb[:16])


########################################################################
# user reminders
########################################################################


@pytest.mark.django_db
def test_crm_user_reminder_not_accessible_wo_perm(request, client):
    site = get_current_site(request)

    o = baker.make(auth_models.User)
    o.profile.sites.add(site)

    url = reverse("crm-user-reminders", args=[o.id])
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_reminder_not_accessible_other_site(request, client):
    site = get_current_site(request)
    other = baker.make(site_models.Site)
    o = baker.make(auth_models.User)
    o.profile.sites.add(other)

    url = reverse("crm-user-reminders", args=[o.id])
    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_crm_user_reminder_accessible_w_perm(request, client):
    site = get_current_site(request)
    # other = baker.make(site_models.Site)

    o = baker.make(auth_models.User)
    o.profile.sites.add(site)

    # on_site = baker.make(
    #     reminders_models.Reminder, site=site, recipient=o, emailed=True
    # )
    # other_site = baker.make(
    #     reminders_models.Reminder, site=other, recipient=o, emailed=True
    # )
    # other_user = baker.make(
    #     reminders_models.Reminder, site=site, emailed=True
    # )

    url = reverse("crm-user-reminders", args=[o.id])
    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    # assertContains(response, on_site.verb[:16])
    # assertNotContains(response, other_site.verb[:16])
    # assertNotContains(response, other_user.verb[:16])


@pytest.mark.django_db
def test_crm_user_reminder_details_not_accessible_wo_perm(request, client):
    site = get_current_site(request)

    o = baker.make(auth_models.User)
    o.profile.sites.add(site)

    url = reverse("crm-user-reminder-details", args=[o.id, 1])
    with login(client):
        response = client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_crm_user_reminder_details_not_accessible_other_site(request, client):
    site = get_current_site(request)
    other = baker.make(site_models.Site)
    o = baker.make(auth_models.User)
    o.profile.sites.add(other)

    url = reverse("crm-user-reminder-details", args=[o.id, 1])
    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_crm_user_reminder_details_accessible_w_perm(request, client):
    site = get_current_site(request)

    o = baker.make(auth_models.User)
    o.profile.sites.add(site)

    reminder = baker.make(reminders_models.Reminder, site=site, sent_to=o)

    url = reverse("crm-user-reminder-details", args=[o.id, reminder.pk])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.get(url)

    assert response.status_code == 200

    # assertContains(response, on_site.verb[:16])
    # assertNotContains(response, other_site.verb[:16])
    # assertNotContains(response, other_user.verb[:16])


# eof


########################################################################
# bots are out of reach of the crm
########################################################################


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name",
    [
        "crm-user-update",
        "crm-user-set-advisor",
        "crm-user-unset-advisor",
        "crm-user-deactivate",
        "crm-user-reactivate",
    ],
)
@pytest.mark.parametrize("method", ["get", "post"])
def test_crm_user_changes_are_not_available_for_bots(
    client, staff_user, service_account, url_name, method
):
    url = reverse(url_name, args=[service_account.id])

    client.force_login(staff_user)
    response = getattr(client, method)(url)

    assert response.status_code == 404


@pytest.mark.django_db
def test_crm_cannot_deactivate_a_bot(client, current_site, staff_user, service_account):
    """CRM deactivation leaves keys unrevoked, so a later reactivation
    would revive them: the CRM must not touch a bot at all."""
    _, key = ServiceAPIKey.objects.create_key(
        name="svc-bot", user=service_account, site=current_site
    )

    client.force_login(staff_user)
    response = client.post(reverse("crm-user-deactivate", args=[service_account.id]))

    assert response.status_code == 404
    service_account.refresh_from_db()
    assert service_account.is_active is True
    assert service_account.profile.disabled is None
    assert ServiceAPIKey.objects.get_from_key(key).user == service_account


@pytest.mark.django_db
def test_crm_cannot_reactivate_a_bot(client, staff_user, service_account):
    deactivate_user(service_account)

    client.force_login(staff_user)
    response = client.post(reverse("crm-user-reactivate", args=[service_account.id]))

    assert response.status_code == 404
    service_account.refresh_from_db()
    assert service_account.is_active is False


@pytest.mark.django_db
def test_crm_user_details_offers_no_change_on_a_bot(
    client, staff_user, service_account
):
    deactivate_user(service_account)

    client.force_login(staff_user)
    response = client.get(reverse("crm-user-details", args=[service_account.id]))

    assert response.status_code == 200
    assertNotContains(response, reverse("crm-user-update", args=[service_account.id]))
    assertNotContains(
        response, reverse("crm-user-reactivate", args=[service_account.id])
    )
    assertContains(response, "ne peut être réactivé que depuis le serveur")


@pytest.mark.django_db
def test_crm_user_details_offers_changes_on_a_human(client, current_site, staff_user):
    human = baker.make(auth_models.User)
    human.profile.sites.add(current_site)
    deactivate_user(human)

    client.force_login(staff_user)
    response = client.get(reverse("crm-user-details", args=[human.id]))

    assertContains(response, reverse("crm-user-update", args=[human.id]))
    assertContains(response, reverse("crm-user-reactivate", args=[human.id]))


@pytest.mark.django_db
def test_crm_user_unset_advisor_keeps_units_of_other_country(request, client, units_01):
    site = get_current_site(request)
    fr_unit, be_unit = units_01

    end_user = baker.make(auth_models.User)
    end_user.profile.sites.add(site)
    end_user.profile.admin_units_1.set([fr_unit, be_unit])

    with login(client) as user:
        assign_perm("use_crm", user, site)
        response = client.post(reverse("crm-user-unset-advisor", args=[end_user.id]))

    assert response.status_code == 302
    assert list(end_user.profile.admin_units_1.all()) == [be_unit]
