# encoding: utf-8

"""
Utilities for home application

authors: raphael@beta.gouv.fr, guillaume.libersat@beta.gouv.fr
created: 2021-06-08 09:56:53 CEST
"""

import os
from typing import Optional

import sentry_sdk
from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm
from sib_api_v3_sdk.rest import ApiException

from recoco.apps.communication import constants as communication_constants
from recoco.apps.communication.api import send_email
from recoco.apps.survey import models as survey_models
from recoco.utils import assign_site_staff, get_group_for_site

from ... import utils
from ..communication.helpers import normalize_user_name
from ..crm.models import Note
from . import models


def get_current_site_sender():
    """Returns the identity for current site email sender"""
    current_site = Site.objects.get_current()
    try:
        site_config = current_site.configuration
    except models.SiteConfiguration.DoesNotExist:
        return settings.DEFAULT_FROM_EMAIL

    if not site_config.sender_name:
        return settings.DEFAULT_FROM_EMAIL

    return f"{site_config.sender_name} <{settings.DEFAULT_SENDER_EMAIL}>"


def make_new_site(
    name: str,
    domain: str,
    sender_name: str,
    contact_form_recipient: str,
    legal_address: str,
    admin_user: Optional[User] = None,
    email_logo: Optional[str] = "",
) -> Site:
    """Return a new site with given name/domain or None if exists"""
    if Site.objects.filter(domain=domain).count():
        raise Exception(f"The domain {domain} already used")

    with transaction.atomic():
        site = Site.objects.create(name=name, domain=domain)

        survey, created = survey_models.Survey.objects.get_or_create(
            site=site,
            defaults={
                "name": f"Questionnaire par défaut de {name}",
            },
        )

        if created:
            # if we just created the survey, create initial sample questions
            question_set = survey_models.QuestionSet.objects.create(
                survey=survey, heading=f"Thématique d'exemple de '{name}'"
            )
            survey_models.Question.objects.create(
                question_set=question_set,
                text=f"Ceci est une question exemple de '{name}'",
            )

        site_config = models.SiteConfiguration.objects.create(
            site=site,
            project_survey=survey,
            sender_name=sender_name,
            contact_form_recipient=contact_form_recipient,
            legal_address=legal_address,
        )

        if email_logo:
            with open(email_logo, "rb") as email_logo_file:
                dj_file = File(email_logo_file)
                filename = os.path.basename(email_logo)
                site_config.email_logo.save(f"{name}_{filename}", dj_file, save=True)

        with settings.SITE_ID.override(site.pk):
            for group_name, permissions in models.SITE_GROUP_PERMISSIONS.items():
                group = get_group_for_site(group_name, site, create=True)
                for perm_name in permissions:
                    assign_perm(perm_name, group, obj=site)

            if admin_user:
                assign_site_staff(site, admin_user)

        return site

    return None


class UnavailableAccountException(Exception):
    pass


def find_verified_human_for_site(email, site):
    """Return the user with given email or None if there is none yet

    An existing account must already belong to the site, so that a site cannot
    pull in accounts from another one, and cannot be a bot nor disabled.
    """
    # the username and the main email are trusted as is, other addresses must be
    # verified, as anyone can add the address of someone else to their account
    verified_addresses = EmailAddress.objects.filter(email__iexact=email, verified=True)
    users = User.objects.filter(
        Q(username__iexact=email)
        | Q(email__iexact=email)
        | Q(pk__in=verified_addresses.values("user_id"))
    ).order_by("pk")

    for user in users:
        if (
            not user.is_active
            or user.profile.is_bot
            or site not in user.profile.sites.all()
        ):
            raise UnavailableAccountException(
                "Cette adresse correspond à un compte qui n'est pas utilisable ici."
            )

    return users.first()


def get_verified_human_for_site(email, site):
    """Return the user with given email, whose account must be usable on the site"""
    user = find_verified_human_for_site(email, site)

    if user is None:
        raise UnavailableAccountException(
            "Aucun compte utilisable ici ne correspond à cette adresse."
        )

    return user


@transaction.atomic
def get_or_create_user_for_site(email, site):
    """Return the user with given email, created on the site if needed"""
    user = find_verified_human_for_site(email, site)

    if user is None:
        email = email.lower()
        user = User.objects.create_user(username=email, email=email)
        user.profile.sites.add(site)

    return user


# rgpd users auto deletion

FIRST_WARNING_DAYS_BEFORE = 30
SECOND_WARNING_DAYS_BEFORE = 7
DELETION_ABSENT_FOR_DAYS = 365 * 2
MAX_ACTIVITY_DISPLAY = 30


def delete_user(user: User):
    user.first_name = ""
    user.last_name = "Utilisateur supprimé"
    user.email = f"{user.id}@deleted.recoconseil.fr"
    user.username = user.email
    user.is_active = False
    user.is_superuser = False  # just in case
    user.last_login = None
    user.save()
    user.set_unusable_password()

    user.profile.phone_no = ""
    user.profile.organization_position = ""
    user.profile.previous_activity_at = None
    user.profile.previous_deletion_warning_at = None
    user.profile.previous_activity_site = None
    user.profile.nb_deletion_warnings = 0
    user.profile.deleted = timezone.now()
    user.profile.save()

    EmailAddress.objects.filter(user_id=user.id).delete()
    SocialAccount.objects.filter(user_id=user.id).delete()
    user_content_type = ContentType.objects.get_for_model(User)
    Note.objects.filter(
        content_type_id=user_content_type.id, object_id=user.id
    ).delete()


def deactivate_user(user: User):
    user.is_active = False
    user.save()
    profile = user.profile
    profile.disabled = timezone.now()
    profile.save()


def reactivate_user(crm_user: User):
    crm_user.is_active = True
    crm_user.save()
    profile = crm_user.profile
    profile.disabled = None
    profile.save()


def send_deletion_warning_to_profiles(profiles, warning_time):
    template = (
        communication_constants.TPL_RGDP_DELETION_FIRST_WARNING
        if warning_time == 1
        else communication_constants.TPL_RGDP_DELETION_SECOND_WARNING
    )
    error_profile_ids = []
    for profile in profiles.filter(disabled=None):
        if profile.previous_activity_site is None:
            sentry_sdk.capture_exception(
                Site.DoesNotExist(
                    f"No 'previous_activity_site' for user {profile.user.id}. They could not be warned about incoming deletion"
                )
            )
            continue
        with settings.SITE_ID.override(profile.previous_activity_site):
            try:
                send_email(
                    template_name=template,
                    recipients=[
                        {
                            "name": normalize_user_name(profile.user),
                            "email": profile.user.email,
                        }
                    ],
                    params={
                        "dashboard_url": utils.build_absolute_url(
                            reverse("projects-project-list")
                            if profile.user.groups.filter(
                                name__contains="advisor"
                            ).exists()
                            else reverse("home"),
                            auto_login_user=profile.user,
                        )
                    },
                )
            except ApiException:
                error_profile_ids.append(profile.id)
            except ValidationError:
                error_profile_ids.append(profile.id)
    return error_profile_ids


# eof
