import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import models as auth_models
from django.contrib.sites.models import Site
from model_bakery import baker

from recoco.apps.home.utils import (
    UnavailableAccountException,
    find_verified_human_for_site,
    get_verified_human_for_site,
)

########################################################################
# find user for site
########################################################################


@pytest.mark.django_db
def test_find_verified_human_for_site_returns_none_for_unknown_email(current_site):
    assert find_verified_human_for_site("jane@example.com", current_site) is None


@pytest.mark.django_db
def test_find_verified_human_for_site_returns_user_of_the_site_by_username(
    current_site, staff_user
):
    staff_user.username = "Jane@Example.com"
    staff_user.save()

    assert find_verified_human_for_site("jane@example.com", current_site) == staff_user


@pytest.mark.django_db
def test_find_verified_human_for_site_returns_user_of_the_site_by_email(
    current_site, staff_user
):
    staff_user.email = "Jane@Example.com"
    staff_user.save()

    assert find_verified_human_for_site("jane@example.com", current_site) == staff_user


@pytest.mark.django_db
def test_find_verified_human_for_site_refuses_user_of_another_site_by_username(
    current_site,
):
    user = baker.make(auth_models.User, username="jane@example.com")
    user.profile.sites.add(baker.make(Site))

    with pytest.raises(UnavailableAccountException):
        find_verified_human_for_site("jane@example.com", current_site)


@pytest.mark.django_db
def test_find_verified_human_for_site_refuses_user_of_another_site_by_email(
    current_site,
):
    user = baker.make(auth_models.User, email="jane@example.com")
    user.profile.sites.add(baker.make(Site))

    with pytest.raises(UnavailableAccountException):
        find_verified_human_for_site("jane@example.com", current_site)


@pytest.mark.django_db
def test_find_verified_human_for_site_returns_user_with_verified_address(
    current_site, staff_user
):
    baker.make(EmailAddress, user=staff_user, email="jane@example.com", verified=True)

    assert find_verified_human_for_site("Jane@example.com", current_site) == staff_user


@pytest.mark.django_db
def test_find_verified_human_for_site_ignores_unverified_address(
    current_site, staff_user
):
    baker.make(EmailAddress, user=staff_user, email="jane@example.com", verified=False)

    assert find_verified_human_for_site("jane@example.com", current_site) is None


@pytest.mark.django_db
def test_find_verified_human_for_site_refuses_verified_address_of_another_site(
    current_site,
):
    user = baker.make(auth_models.User)
    user.profile.sites.add(baker.make(Site))
    baker.make(EmailAddress, user=user, email="jane@example.com", verified=True)

    with pytest.raises(UnavailableAccountException):
        find_verified_human_for_site("jane@example.com", current_site)


@pytest.mark.django_db
def test_find_verified_human_for_site_refuses_bot(current_site, service_account):
    with pytest.raises(UnavailableAccountException):
        find_verified_human_for_site(service_account.username, current_site)


@pytest.mark.django_db
def test_find_verified_human_for_site_refuses_disabled_account(
    current_site, staff_user
):
    staff_user.is_active = False
    staff_user.save()

    with pytest.raises(UnavailableAccountException):
        find_verified_human_for_site(staff_user.username, current_site)


########################################################################
# get user for site
########################################################################


@pytest.mark.django_db
def test_get_verified_human_for_site_returns_user_of_the_site(current_site, staff_user):
    assert get_verified_human_for_site(staff_user.username, current_site) == staff_user


@pytest.mark.django_db
def test_get_verified_human_for_site_refuses_unknown_email(current_site):
    with pytest.raises(UnavailableAccountException):
        get_verified_human_for_site("jane@example.com", current_site)
