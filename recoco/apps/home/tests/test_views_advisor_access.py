from unittest.mock import Mock, patch

import pytest
from actstream import models as action_models
from django.contrib.auth.models import User
from django.core import mail
from django.urls import reverse
from model_bakery import baker
from notifications import models as notifications_models

from recoco import verbs
from recoco.apps.geomatics.models import AdministrativeUnit1, Country
from recoco.apps.home.adapters import UVAccountAdapter
from recoco.apps.home.config import SIGNUP_USER_ID_SESSION_KEY
from recoco.apps.home.forms import AdvisorAccessRequestForm
from recoco.apps.home.models import AdvisorAccessRequest, SiteConfiguration
from recoco.utils import confirm_mail, login


def _set_signup_user_id_in_session(client, user):
    session = client.session
    session[SIGNUP_USER_ID_SESSION_KEY] = user.pk
    session.save()


class TestAdvisorAccessRequestView:
    @pytest.mark.django_db
    def test_redirect_anonymous(self, client, current_site):
        baker.make(SiteConfiguration, site=current_site)
        response = client.get(reverse("advisor-access-request"))
        assert response.status_code == 302
        assert response.url == "/accounts/signup/?next=%2Fadvisor-access-request"

    @pytest.mark.django_db
    def test_redirect_advisor(self, client, current_site):
        baker.make(SiteConfiguration, site=current_site)

        with login(client, groups=["example_com_advisor"]):
            # _set_signup_user_id_in_session(client, user)
            response = client.get(reverse("advisor-access-request"))
            assert response.status_code == 302
            assert response.url == "/"

    @pytest.mark.django_db
    def test_get_request(self, client, current_site, site_country):
        user = baker.make(User)
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="64",
            name="Pyrénées-Atlantiques",
        )
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="33",
            name="Gironde",
        )
        _set_signup_user_id_in_session(client, user)

        advisor_access_request = baker.make(
            AdvisorAccessRequest, site=current_site, user=user
        )
        advisor_access_request.admin_units_1.add(
            baker.make(
                AdministrativeUnit1,
                admin_unit_0__country=site_country,
                code="40",
                name="Landes",
            )
        )

        response = client.get(reverse("advisor-access-request"))
        assert response.status_code == 200
        assert response.context["advisor_access_request"] == advisor_access_request
        assert response.context["form"] is not None
        assert response.context["departments"] == [
            {"name": "Gironde", "code": "33"},
            {"name": "Landes", "code": "40"},
            {"name": "Pyrénées-Atlantiques", "code": "64"},
        ]
        assert response.context["selected_departments"] == ["40"]

    @pytest.mark.django_db(transaction=True)
    def test_post_request(
        self, client, current_site, site_country, staff_user, admin_user
    ):
        user = baker.make(User)
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="64",
            name="Pyrénées-Atlantiques",
        )
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="33",
            name="Gironde",
        )
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="40",
            name="Landes",
        )
        _set_signup_user_id_in_session(client, user)

        response = client.get(reverse("advisor-access-request"))
        assert response.status_code == 200
        assert response.context.get("advisor_access_request") is None

        assert AdvisorAccessRequest.objects.count() == 0

        response = client.post(
            reverse("advisor-access-request"),
            data={
                "advisor_access_type": "Regional",
                "admin_units_1": ["64", "33"],
                "comment": "Merci pour votre aide !",
            },
        )
        assert response.status_code == 302
        assert response.url == reverse("account_email_verification_sent")

        advisor_access_request = (
            AdvisorAccessRequest.objects.filter(site=current_site)
            .prefetch_related("admin_units_1")
            .first()
        )
        assert advisor_access_request is not None
        assert advisor_access_request.user == user
        assert advisor_access_request.status == "PENDING"
        assert advisor_access_request.admin_units_1.count() == 2
        assert advisor_access_request.comment == "Merci pour votre aide !"

        assert (
            action_models.Action.objects.filter(verb=verbs.User.ADVISOR_REQUEST).count()
            == 1
        )
        assert (
            notifications_models.Notification.objects.filter(
                verb=verbs.User.ADVISOR_REQUEST
            ).count()
            == 2
        )  # one for admin and one for staff

        # second post with verified user who already submissed request so it should be updated
        confirm_mail(user)

        response = client.post(
            reverse("advisor-access-request"),
            data={
                "advisor_access_type": "Regional",
                "admin_units_1": ["64", "33", "40"],
                "comment": "Test comment",
            },
        )

        # updating an already-pending request logs the (verified) user
        # in again and redirects to the pending page, same as above.
        assert response.status_code == 302
        assert response.url == reverse("advisor-access-request-pending")

        advisor_access_request.refresh_from_db()
        assert AdvisorAccessRequest.objects.count() == 1
        assert advisor_access_request.admin_units_1.count() == 3
        assert advisor_access_request.comment == "Test comment"

        # should not notify again if request is only modified
        assert (
            action_models.Action.objects.filter(verb=verbs.User.ADVISOR_REQUEST).count()
            == 1
        )
        assert (
            notifications_models.Notification.objects.filter(
                verb=verbs.User.ADVISOR_REQUEST
            ).count()
            == 2
        )  # one for admin and one for staff

    @pytest.mark.django_db(transaction=True)
    def test_post_request_national_no_dep_ok(
        self, client, current_site, site_country, staff_user, admin_user
    ):
        user = baker.make(User)
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="40",
            name="Landes",
        )
        _set_signup_user_id_in_session(client, user)

        response = client.get(reverse("advisor-access-request"))
        assert response.status_code == 200
        assert response.context.get("advisor_access_request") is None

        assert AdvisorAccessRequest.objects.count() == 0

        response = client.post(
            reverse("advisor-access-request"),
            data={
                "advisor_access_type": "National",
                "comment": "Merci pour votre aide !",
            },
        )

        assert response.status_code == 302
        assert response.url == reverse("account_email_verification_sent")

        advisor_access_request = (
            AdvisorAccessRequest.objects.filter(site=current_site)
            .prefetch_related("admin_units_1")
            .first()
        )
        assert advisor_access_request is not None
        assert advisor_access_request.user == user
        assert advisor_access_request.status == "PENDING"
        assert advisor_access_request.admin_units_1.count() == 0
        assert advisor_access_request.comment == "Merci pour votre aide !"

    @pytest.mark.django_db(transaction=True)
    def test_full_flow_redirect_proper_success_page(
        self, client, current_site, site_country, mocker, staff_user, admin_user
    ):
        baker.make(
            AdministrativeUnit1,
            admin_unit_0__country=site_country,
            code="40",
            name="Landes",
        )
        user = baker.make(User, email="not-null@email.address")
        _set_signup_user_id_in_session(client, user)

        spy_adapter = mocker.spy(UVAccountAdapter, "get_email_confirmation_url")

        response = client.get(reverse("advisor-access-request"))
        assert response.status_code == 200
        assert response.context.get("advisor_access_request") is None

        response = client.post(
            reverse("advisor-access-request"),
            data={
                "advisor_access_type": "National",
                "comment": "Merci pour votre aide !",
            },
        )

        # waits for email validation
        assert response.status_code == 302
        assert response.url == reverse("account_email_verification_sent")
        assert len(mail.outbox) == 1
        assert "Confirmez votre adresse email" in mail.outbox[0].subject

        confirm_email_url = spy_adapter.spy_return
        response = client.get(confirm_email_url, follow=True)
        last_url, status_code = response.redirect_chain[-1]
        assert last_url == reverse("advisor-access-request-pending")


class TestAdvisorAccessRequestModeratorView:
    @pytest.mark.django_db
    def test_redirect_anonymous(self, client):
        response = client.get(reverse("advisor-access-request-moderator", args=[1]))
        assert response.status_code == 302
        assert response.url == "/accounts/login/?next=/advisor-access-request/1/"

    @pytest.mark.django_db
    @patch("recoco.apps.projects.utils.is_project_moderator", Mock(return_value=False))
    def test_not_project_moderator(self, client):
        with login(client):
            response = client.get(
                client.get(reverse("advisor-access-request-moderator", args=[1]))
            )
            # FIXME:
            assert response.status_code != 200
            # assert response.status_code == 403

    @pytest.mark.django_db
    @patch("recoco.apps.projects.utils.is_project_moderator", Mock(return_value=True))
    def test_object_not_found(self, client):
        with login(client):
            response = client.get(
                client.get(reverse("advisor-access-request-moderator", args=[1]))
            )
            assert response.status_code == 404

    @pytest.mark.django_db
    @patch("recoco.apps.projects.utils.is_project_moderator", Mock(return_value=True))
    def test_get_request(self, client, current_site, site_country):
        advisor_access_request = baker.make(AdvisorAccessRequest, site=current_site)
        advisor_access_request.admin_units_1.add(
            baker.make(
                AdministrativeUnit1,
                admin_unit_0__country=site_country,
                code="64",
                name="Pyrénées-Atlantiques",
            ),
            baker.make(
                AdministrativeUnit1,
                admin_unit_0__country=site_country,
                code="33",
                name="Gironde",
            ),
        )

        url = reverse(
            "advisor-access-request-moderator", args=[advisor_access_request.id]
        )

        with login(client):
            response = client.get(url)
            assert response.status_code == 200
            assert response.context["advisor_access_request"] == advisor_access_request
            assert response.context["departments"] == [
                {"name": "Gironde", "code": "33"},
                {"name": "Pyrénées-Atlantiques", "code": "64"},
            ]
            assert response.context["selected_departments"] == ["33", "64"]
            assert response.context["form"] is not None

            advisor_access_request.status = "ACCEPTED"
            advisor_access_request.save()

            response = client.get(url)
            assert response.status_code == 302
            assert response.url == reverse("projects-moderation-list")

    @pytest.mark.django_db
    @patch("recoco.apps.projects.utils.is_project_moderator", Mock(return_value=True))
    def test_post_request(self, client, current_site, site_country):
        advisor_access_request = baker.make(AdvisorAccessRequest, site=current_site)
        (
            baker.make(
                AdministrativeUnit1,
                admin_unit_0__country=site_country,
                code="64",
                name="Pyrénées-Atlantiques",
            ),
        )
        (
            baker.make(
                AdministrativeUnit1,
                admin_unit_0__country=site_country,
                code="33",
                name="Gironde",
            ),
        )

        url = reverse(
            "advisor-access-request-moderator", args=[advisor_access_request.id]
        )

        with login(client):
            response = client.post(
                url,
                data={
                    "advisor_access_type": "Regional",
                    "admin_units_1": ["dummy_code"],
                },
            )
            assert response.status_code == 200
            assert response.context["form"].errors is not None

            response = client.post(
                url,
                data={
                    "advisor_access_type": "Regional",
                    "admin_units_1": ["64", "33"],
                    "comment": "Merci pour votre aide !",
                },
            )
            assert response.status_code == 302
            assert response.url == reverse("projects-moderation-list")

        advisor_access_request.refresh_from_db()
        assert list(
            advisor_access_request.admin_units_1.values_list("code", flat=True)
        ) == ["33", "64"]


@pytest.mark.django_db
def test_advisor_access_request_form_resolves_code_in_site_country(site_country):
    belgium = baker.make(Country, code="BE")
    fr_unit = baker.make(
        AdministrativeUnit1, admin_unit_0__country=site_country, code="01"
    )
    baker.make(AdministrativeUnit1, admin_unit_0__country=belgium, code="01")

    form = AdvisorAccessRequestForm(
        data={
            "advisor_access_type": "Regional",
            "admin_units_1": ["01"],
            "comment": "Merci",
        }
    )

    assert form.is_valid(), form.errors
    assert list(form.cleaned_data["admin_units_1"]) == [fr_unit]
