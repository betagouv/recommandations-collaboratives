from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from guardian.shortcuts import assign_perm
from model_bakery import baker

from recoco.apps.addressbook.models import Organization


class TestUserViewSet:
    URL_NAME = "api-users-list"

    def payload(self, **overrides):
        data = {
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "phone_no": "+33612345678",
            "organization_name": "Mairie de Test",
            "organization_position": "Maire",
        }
        data.update(overrides)
        return data

    @pytest.fixture
    def granted_bot_client(self, current_site, service_account, bot_client):
        assign_perm("sites.manage_users", service_account, current_site)
        return bot_client

    @pytest.mark.django_db
    def test_bot_with_perm_creates_user(self, granted_bot_client, current_site):
        response = granted_bot_client.post(
            reverse(self.URL_NAME), self.payload(), format="json"
        )

        assert response.status_code == 201, response.data
        assert set(response.data) == {"id", "first_name", "last_name", "email"}

        user = User.objects.get(pk=response.data["id"])
        assert user.username == "ada@example.com"
        assert user.email == "ada@example.com"
        assert (user.first_name, user.last_name) == ("Ada", "Lovelace")
        assert not user.has_usable_password()

        profile = user.profile
        assert str(profile.phone_no) == "+33612345678"
        assert profile.organization_position == "Maire"
        assert profile.organization.name == "Mairie de Test"
        assert current_site in profile.sites.all()
        assert current_site in profile.organization.sites.all()

    @pytest.mark.django_db
    def test_existing_organization_is_reused_case_insensitively(
        self, granted_bot_client
    ):
        existing = baker.make(Organization, name="Mairie de Test")

        response = granted_bot_client.post(
            reverse(self.URL_NAME),
            self.payload(organization_name="mairie de test"),
            format="json",
        )

        assert response.status_code == 201, response.data
        assert Organization.objects.filter(name__iexact="mairie de test").count() == 1
        assert User.objects.get(pk=response.data["id"]).profile.organization == existing

    @pytest.mark.django_db
    def test_duplicate_email_is_rejected(self, granted_bot_client):
        baker.make(User, username="ada@example.com", email="ada@example.com")

        response = granted_bot_client.post(
            reverse(self.URL_NAME), self.payload(email="ADA@example.com"), format="json"
        )

        assert response.status_code == 400
        assert "email" in response.data
        assert User.objects.filter(email__iexact="ada@example.com").count() == 1

    MISSING = object()

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        "field,value",
        [
            ("first_name", MISSING),
            ("first_name", ""),
            ("last_name", MISSING),
            ("email", MISSING),
            ("email", "not-an-email"),
            ("phone_no", "not-a-phone"),
            ("organization_name", MISSING),
        ],
    )
    def test_invalid_payload_is_rejected(self, granted_bot_client, field, value):
        data = self.payload()
        if value is self.MISSING:
            del data[field]
        else:
            data[field] = value

        response = granted_bot_client.post(reverse(self.URL_NAME), data, format="json")

        assert response.status_code == 400
        assert field in response.data
        assert not User.objects.filter(username="ada@example.com").exists()

    @pytest.mark.django_db
    def test_no_user_left_behind_on_failure(self, granted_bot_client):
        with mock.patch(
            "recoco.apps.home.serializers.get_or_create_organization",
            side_effect=RuntimeError("boom"),
        ):
            with pytest.raises(RuntimeError):
                granted_bot_client.post(
                    reverse(self.URL_NAME), self.payload(), format="json"
                )

        assert not User.objects.filter(username="ada@example.com").exists()

    @pytest.mark.django_db
    def test_bot_without_perm_is_refused(self, bot_client):
        response = bot_client.post(
            reverse(self.URL_NAME), self.payload(), format="json"
        )

        assert response.status_code == 403
        assert not User.objects.filter(username="ada@example.com").exists()

    @pytest.mark.django_db
    def test_human_session_is_refused(self, api_client, admin_user):
        # site admins hold every site permission, but only a bot key may create users
        api_client.force_authenticate(admin_user)

        response = api_client.post(
            reverse(self.URL_NAME), self.payload(), format="json"
        )

        assert response.status_code == 403
        assert not User.objects.filter(username="ada@example.com").exists()
