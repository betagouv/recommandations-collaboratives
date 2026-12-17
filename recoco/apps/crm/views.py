"""
Views for crm application

author  : raphael.marvie@beta.gouv.fr,guillaume.libersat@beta.gouv.fr
created : 2022-07-20 12:27:25 CEST
"""

import csv
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta

from actstream import action
from actstream.models import Action
from allauth.account.models import EmailAddress
from allauth.account.utils import filter_users_by_email, setup_user_email
from django import forms as django_forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.contrib.sites.models import Site
from django.core.cache import cache
from django.core.cache.utils import make_template_fragment_key
from django.core.exceptions import BadRequest
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    BooleanField,
    Case,
    CharField,
    Count,
    Exists,
    ExpressionWrapper,
    F,
    FloatField,
    Func,
    Max,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods
from django.views.generic.base import TemplateView
from django.views.generic.edit import UpdateView
from notifications import models as notifications_models
from watson import search as watson

from recoco import verbs
from recoco.apps.addressbook import models as addressbook_models
from recoco.apps.addressbook.models import Organization
from recoco.apps.communication import api
from recoco.apps.conversations.models import Message, RecommendationNode
from recoco.apps.crm import filters, forms, models
from recoco.apps.crm.forms import SiteConfigurationForm
from recoco.apps.geomatics import models as geomatics
from recoco.apps.geomatics.serializers import RegionSerializer
from recoco.apps.home import models as home_models
from recoco.apps.home.adapters import send_confirmation_email
from recoco.apps.home.utils import (
    MAX_ACTIVITY_DISPLAY,
    deactivate_user,
    reactivate_user,
)
from recoco.apps.onboarding import utils as onboarding_utils
from recoco.apps.plugins.manager import get_plugin_manager, get_site_plugin_manager
from recoco.apps.plugins.utils import exclude_disabled_plugin_objects
from recoco.apps.projects.models import (
    Document,
    Project,
    ProjectMember,
    ProjectSite,
    ProjectSwitchtender,
    Topic,
)
from recoco.apps.projects.templatetags.projects_extra import (
    is_admin_for_current_site,
    is_staff_for_current_site,
)
from recoco.apps.projects.utils import delete_project
from recoco.apps.reminders import models as reminders_models
from recoco.apps.resources.models import Category
from recoco.apps.tasks.models import Task
from recoco.utils import (
    AuthenticatedFeed,
    check_if_advisor,
    get_group_for_site,
    has_perm,
    has_perm_or_403,
    make_group_name_for_site,
)


def site_projects_action_stream(site):
    ctype = ContentType.objects.get_for_model(Project)

    actions = exclude_disabled_plugin_objects(
        Action.objects.filter(site=site),
        "actor_content_type",
        "action_object_content_type",
        "target_content_type",
    )
    return (
        actions.filter(
            Q(target_content_type=ctype)
            | Q(action_object_content_type=ctype)
            | Q(actor_content_type=ctype)
            | Q(verb=verbs.User.ADVISOR_REQUEST)
            | Q(verb=verbs.User.ADVISOR_REJECTED)
            | Q(verb=verbs.User.ADVISOR_ACCEPTED)
        )
        .order_by("-timestamp")
        # https://docs.djangoproject.com/en/5.1/ref/contrib/contenttypes/#genericprefetch
        .prefetch_related(
            GenericPrefetch("actor", [User.objects.all()]),
            "action_object",  # todo GenericPrefetch list querysets of relevant objects
            GenericPrefetch(
                "target",
                [
                    # _base_manager to not silently miss projects
                    Project._base_manager.select_related("commune"),
                    Site.objects.all(),
                ],
            ),
        )
    )


class CRMSiteDashboardView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    template_name = "crm/site_dashboard.html"

    def test_func(self):
        return has_perm(self.request.user, "use_crm", self.request.site)

    def get_context_data(self, *orgs, **kwargs):
        context = super().get_context_data(*orgs, **kwargs)
        context["search_form"] = forms.CRMSearchForm()
        context["projects_waiting"] = Project.on_site.filter(
            project_sites__status="DRAFT", project_sites__site=self.request.site
        ).count()
        context["project_model"] = Project
        context["user_model"] = User

        context["site_action_stream"] = site_projects_action_stream(
            self.request.site
        ).exclude(verb=verbs.User.LOGIN)[:3]
        context["login_stream"] = (
            Action.objects.filter(site=self.request.site, verb=verbs.User.LOGIN)
            .order_by("-timestamp")
            .prefetch_related(GenericPrefetch("actor", [User.objects.all()]))
            .filter()[:50]
        )
        context["crm_notif_stream"] = (
            self.request.user.notifications.filter(public=False)
            .filter(site=self.request.site)
            .filter(Q(verb=verbs.CRM.NOTE_CREATED))
            .order_by("-timestamp")
            .prefetch_related("actor", "action_object", "target")
        )

        # Consume notifications
        if not self.request.user.is_hijacked:
            context["crm_notif_stream"].mark_all_as_read()

        return context


@login_required
def crm_search(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    search_form = forms.CRMSearchForm(request.POST or request.GET or None)

    if search_form.is_valid():
        site = request.site
        query = search_form.cleaned_data["query"]

        all_sites_search_results = watson.search(
            query,
            models=(
                Project,
                models.ProjectAnnotations,
                User,
                Organization,
                models.Note,
            ),
        )

        def filter_current_site(entry):
            """Since watson does not support related model field filtering,
            take care of that afterwards"""
            obj = entry.object

            if hasattr(obj, "sites"):
                if request.site in obj.sites.all():
                    return True

            if hasattr(obj, "site"):
                if request.site == obj.site:
                    return True

            if hasattr(obj, "profile"):
                if request.site in obj.profile.sites.all():
                    return True

            return False

        search_results = list(filter(filter_current_site, all_sites_search_results))

        # Used to remove duplicate project also found in ProjectAnnotation
        project_ids = {
            entry.object.pk
            for entry in search_results
            if isinstance(entry.object, Project)
        }
        search_results = [
            entry
            for entry in search_results
            if not (
                isinstance(entry.object, models.ProjectAnnotations)
                and entry.object.project_id in project_ids
            )
        ]

        grouped_search_results = OrderedDict(
            (
                (
                    "projects",
                    {"label": "dossier", "items": []},
                ),
                (
                    "users",
                    {
                        "label": "utilisateur",
                        "items": [],
                    },
                ),
                (
                    "organizations",
                    {
                        "label": "organisation",
                        "items": [],
                    },
                ),
                ("notes", {"label": "note", "items": []}),
            )
        )

        is_empty_result = not search_results

        # Count of Orga CRM note
        organization_ct = ContentType.objects.get_for_model(Organization)

        for entry in search_results:
            obj = entry.object
            if isinstance(obj, (Project, models.ProjectAnnotations)):
                grouped_search_results["projects"]["items"].append(entry)
            elif isinstance(obj, User):
                grouped_search_results["users"]["items"].append(entry)
            elif isinstance(obj, Organization):
                org_user_ids = User.objects.filter(
                    profile__in=obj.registered_profiles.all(),
                    profile__sites=site,
                ).values("id")
                obj.members_count = org_user_ids.count()
                obj.projects_count = (
                    Project.on_site.filter(
                        Q(members__in=org_user_ids) | Q(switchtenders__in=org_user_ids)
                    )
                    .distinct()
                    .count()
                )
                obj.notes_count = models.Note.on_site.filter(
                    object_id=obj.pk,
                    content_type=organization_ct,
                ).count()
                grouped_search_results["organizations"]["items"].append(entry)
            elif isinstance(obj, models.Note):
                grouped_search_results["notes"]["items"].append(entry)

    return render(request, "crm/search_results.html", locals())


########################################################################
# tenancy
########################################################################


class SiteConfigurationUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    form_class = SiteConfigurationForm
    template_name = "crm/siteconfiguration_update.html"
    success_url = reverse_lazy("crm-site-configuration")

    def test_func(self):
        return has_perm(
            self.request.user, "sites.manage_configuration", self.request.site
        )

    def get_object(self, queryset=None):
        return self.request.site.configuration

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        pm = get_plugin_manager()
        context["registered_plugins"] = {name for name, _ in pm.list_name_plugin()}
        return context

    def form_valid(self, form):
        # Invalidate cache for CRISP token
        key = make_template_fragment_key("crisp", [self.request.site])
        cache.delete(key)

        messages.success(self.request, "Les paramètres du site ont été enregistrés.")
        return super().form_valid(form)


@login_required
def siteconfiguration_tags(request: HttpRequest):
    has_perm_or_403(request.user, "sites.manage_configuration", request.site)

    site_configuration = request.site.configuration

    template_name = "crm/siteconfiguration_tags.html"

    if request.method == "POST" and request.htmx:
        template_name = "crm/siteconfiguration_tags_table.html"

        match request.POST.get("action"):
            case "remove":
                tag_name = request.POST.get("tag_name")
                if tag_name:
                    with transaction.atomic():
                        site_configuration.crm_available_tags.remove(tag_name)
                        for project in Project.on_site.filter(
                            crm_annotations__tags__name__in=[tag_name]
                        ):
                            project.crm_annotations.tags.remove(tag_name)

            case "rename":
                tag_name = request.POST.get("tag_name")
                new_tag_name = request.POST.get("new_tag_name")
                if (
                    tag_name
                    and new_tag_name
                    and tag_name in site_configuration.crm_available_tags.names()
                ):
                    with transaction.atomic():
                        site_configuration.crm_available_tags.remove(tag_name)
                        site_configuration.crm_available_tags.add(new_tag_name)
                        for project in Project.on_site.filter(
                            crm_annotations__tags__name__in=[tag_name]
                        ):
                            project.crm_annotations.tags.remove(tag_name)
                            project.crm_annotations.tags.add(new_tag_name)

            case "add":
                new_tag_name = request.POST.get("new_tag_name")
                if new_tag_name:
                    site_configuration.crm_available_tags.add(new_tag_name)

            case _:
                pass

    tags = site_configuration.crm_available_tags.annotate(
        impacted_count=Subquery(
            Project.objects.filter(
                crm_annotations__tags__name=OuterRef("name"),
                sites=request.site.id,
                deleted__isnull=True,
            )
            .order_by()
            .annotate(count=Func(F("id"), function="Count"))
            .values("count")
        )
    ).order_by("name")

    return render(
        request,
        template_name,
        context={"tags": tags},
    )


########################################################################
# organizations
########################################################################


def get_queryset_for_site_organizations(site):
    """Return queryset of organizations from addressbook site or w/ user on site"""
    return (
        Organization.objects.filter(Q(sites=site) | Q(registered_profiles__sites=site))
        .prefetch_related("departments")
        .distinct()
    )


@login_required
def organization_list(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    selected_departments = request.GET.getlist("departments")

    # organization from addressbook current site or w/ user on site
    qs = get_queryset_for_site_organizations(request.site).annotate(
        members_count=Coalesce(
            Subquery(
                home_models.UserProfile.objects.filter(
                    sites=request.site, organization_id=OuterRef("pk")
                )
                .values("organization_id")
                .annotate(count=Count("pk", distinct=True))
                .values("count")
            ),
            0,
        ),
        projects_count=Coalesce(
            Subquery(
                Project.on_site.filter(
                    Q(switchtenders__profile__organization=OuterRef("pk")),
                    # Q(
                    #     switchtenders__profile__sites=request.site
                    # ),  # should I add this line to do as in details ?
                    # | Q(commune__department__organizations=OuterRef("pk"))
                )
                .order_by()
                .values("switchtenders__profile__organization")
                # .distinct()
                # .annotate(v=Value(1))
                # .values("v")
                .annotate(count=Count("pk", distinct=True))
                .values("count")
            ),
            0,
        ),  # uncomment upside to count also unfollowed projects
    )

    organizations = filters.OrganizationFilter(
        request.GET,
        queryset=qs.order_by("name"),
    )

    paginator = Paginator(organizations.qs, 25)
    page_number = request.GET.get("page") or 1
    page_obj = paginator.get_page(page_number)

    # required by default on crm
    search_form = forms.CRMSearchForm()

    # consumed once after a merge to clear the persisted org selection client-side
    just_merged = request.session.pop("org_merge_done", False)

    return render(request, "crm/organization_list.html", locals())


@login_required
def organization_update(request, organization_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    qs = get_queryset_for_site_organizations(request.site)
    organization = get_object_or_404(qs, pk=organization_id)

    if request.method == "POST":
        form = forms.CRMOrganizationForm(request.POST, instance=organization)
        if form.is_valid():
            form.save()
            return redirect(reverse("crm-organization-details", args=[organization.id]))
    else:
        form = forms.CRMOrganizationForm(instance=organization)

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/organization_update.html", locals())


@login_required
def organization_merge(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    qs = get_queryset_for_site_organizations(request.site)

    if request.method == "POST":
        name = request.POST.get("name")
        ids = request.POST.getlist("org_ids", [])
        if not ids:
            return redirect(reverse("crm-organization-list"))
        orgs = [get_object_or_404(qs, pk=id) for id in ids]
        # process to merging of data
        with transaction.atomic():
            update_contacts(orgs)
            update_profiles(orgs)
            merge_organizations_with_name(orgs, name)
        # one-shot flag telling the list page to clear the persisted selection
        request.session["org_merge_done"] = True
        return redirect(reverse("crm-organization-list"))

    merge_form = forms.CRMOrganizationMergeForm(request.GET)

    # required by default on crm
    search_form = forms.CRMSearchForm()

    # get organizations and dependencies for merge summary
    ids = request.GET.getlist("org_ids", [])
    if not ids:
        return redirect(reverse("crm-organization-list"))
    organizations = [get_object_or_404(qs, pk=id) for id in ids]

    # per-organization summary used for the recap cards
    org_summaries = []
    for organization in organizations:
        members = User.objects.filter(
            profile__in=organization.registered_profiles.all()
        )
        advised_projects = Project.on_site.filter(switchtenders__in=members).distinct()
        org_summaries.append(
            {
                "organization": organization,
                "members_count": members.count(),
                "projects_count": advised_projects.count(),
                "departments": organization.departments.all(),
            }
        )

    # aggregated elements that will be attached to the merged organization
    departments = geomatics.Department.objects.filter(
        organizations__in=organizations
    ).distinct()
    profiles = home_models.UserProfile.objects.filter(organization__in=organizations)
    contacts = addressbook_models.Contact.objects.filter(organization__in=organizations)
    projects = Project.on_site.filter(switchtenders__profile__in=profiles).distinct()

    # first request confirmation for merging
    return render(request, "crm/organization_merge.html", locals())


def update_contacts(orgs):
    """Update all the contacts referencing the old organization to the new one"""
    new_org = orgs[0]
    contacts = addressbook_models.Contact.objects.filter(organization__in=orgs)
    contacts.update(organization=new_org)


def update_profiles(orgs):
    """Update all the profiles referencing the old organization to the new one"""
    new_org = orgs[0]
    profiles = home_models.UserProfile.objects.filter(organization__in=orgs)
    profiles.update(organization=new_org)


def merge_organizations_with_name(orgs, name):
    """Merge all orgs departments into first one, and rename it, del all others"""
    new_org = orgs[0]
    old_orgs = orgs[1:]
    # update old depts in new organization
    departments = [
        d for d in geomatics.Department.objects.filter(organizations__in=old_orgs)
    ]
    new_org.departments.add(*departments)
    # update old sites in new organization
    sites = [s for s in Site.objects.filter(organizations__in=old_orgs)]
    new_org.sites.add(*sites)
    # delete old orgs
    old_ids = [o.id for o in old_orgs]
    addressbook_models.Organization.objects.filter(id__in=old_ids).delete()
    # update new organization name
    new_org.name = name
    new_org.save()


@login_required
def organization_details(request, organization_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    qs = get_queryset_for_site_organizations(request.site)
    organization = get_object_or_404(qs, pk=organization_id)
    advisor_group_name = make_group_name_for_site("advisor", request.site)

    participants_everywhere = User.objects.filter(
        profile__organization=organization
    ).order_by("-profile__deleted", "-is_active")

    # clean if we don't need to have their projects anymore
    participants = participants_everywhere.filter(profile__sites=request.site).annotate(
        is_advisor=Exists(
            Group.objects.filter(name=advisor_group_name, user=OuterRef("pk"))
        ),
    )
    active_participant_count = participants.filter(is_active=True).count()

    members_stats = participants.aggregate(
        last_activity=Max("profile__previous_activity_at"),
        last_login=Max("last_login"),
    )
    last_members_activity_at = members_stats["last_activity"]
    last_members_login_at = members_stats["last_login"]

    next_members_reminder = (
        reminders_models.Reminder.on_site.filter(
            project__projectmember__member__in=participants, sent_on=None
        )
        .order_by("deadline")
        .first()
    )

    advised_projects = (
        Project.on_site.filter(switchtenders__in=participants_everywhere)
        .annotate(
            is_current_site=Subquery(
                Exists(
                    ProjectSite.objects.filter(
                        project=OuterRef("pk"), site=request.site.id
                    )
                )
            )
        )
        .distinct()
    )

    org_departments = organization.departments.all()

    participant_ids = list(participants.values_list("id", flat=True))

    user_ct = ContentType.objects.get_for_model(User)

    actions = (
        exclude_disabled_plugin_objects(
            Action.objects.filter(
                site=request.site,
                actor_content_type=user_ct,
                actor_object_id__in=participant_ids,
            ),
            "action_object_content_type",
            "target_content_type",
        )
        .prefetch_related("actor", "action_object", "target")
        .order_by("-timestamp")[:MAX_ACTIVITY_DISPLAY]
    )

    organization_ct = ContentType.objects.get_for_model(Organization)

    org_notes = (
        models.Note.on_site.filter(
            object_id=organization.pk,
            content_type=organization_ct,
        )
        .prefetch_related("tags", "related")
        .select_related("created_by", "content_type")
        .order_by("-updated_on")
    )

    participant_notes = (
        models.Note.on_site.filter(
            object_id__in=participant_ids,
            content_type=user_ct,
        )
        .prefetch_related("tags", "related")
        .select_related("created_by", "content_type")
        .order_by("-updated_on")
    )

    sticky_notes = org_notes.filter(sticky=True)
    notes = org_notes.exclude(sticky=True) | participant_notes

    return render(request, "crm/organization_details.html", locals())


########################################################################
# users
########################################################################


@login_required
def user_list(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    site = request.site
    advisor_group_name = make_group_name_for_site("advisor", site)
    staff_group_name = make_group_name_for_site("staff", site)
    admin_group_name = make_group_name_for_site("admin", site)
    selected_departments = request.GET.getlist("departments")

    base_qs = (
        User.objects.filter(profile__sites=site, profile__deleted__isnull=True)
        .prefetch_related("profile__organization")
        .annotate(
            projects_count=(
                Subquery(
                    Project.objects.filter(
                        Q(
                            pk__in=Subquery(
                                ProjectMember.objects.filter(
                                    member_id=OuterRef(OuterRef("id"))
                                ).values("project_id")
                            )
                        )
                        | Q(
                            pk__in=Subquery(
                                ProjectSwitchtender.objects.filter(
                                    switchtender_id=OuterRef(OuterRef("id"))
                                ).values("project_id")
                            )
                        )
                    )
                    .distinct()
                    .annotate(count=Func(F("id"), function="Count"))
                    .values("count")
                )
            ),
            is_advisor=Exists(
                Group.objects.filter(name=advisor_group_name, user=OuterRef("pk"))
            ),
            is_staff_member=Exists(
                Group.objects.filter(name=staff_group_name, user=OuterRef("pk"))
            ),
            is_admin=Exists(
                Group.objects.filter(name=admin_group_name, user=OuterRef("pk"))
            ),
        )
        .order_by("-date_joined")
    )

    users = filters.UserFilter(request.GET, queryset=base_qs)

    paginator = Paginator(users.qs, 25)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_list.html", locals())


def get_human_user_or_404(request, user_id):
    """A user of the current site that the CRM may change: never a bot, which
    is managed from the server only (reactivating one would revive its keys).
    """
    return get_object_or_404(
        User, pk=user_id, profile__sites=request.site, profile__is_bot=False
    )


@login_required
def user_update(request, user_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_human_user_or_404(request, user_id)
    profile = crm_user.profile

    group_name = make_group_name_for_site("advisor", request.site)
    crm_user_is_advisor = crm_user.groups.filter(name=group_name).exists()

    if request.method == "POST":
        form = forms.CRMProfileForm(request.POST, instance=profile)
        if form.is_valid():
            if crm_user.profile.deleted:
                form.add_error(None, "Cannot update a deleted user")
            with transaction.atomic():
                username = form.cleaned_data.get("username")
                email_changed = username != crm_user.username
                if email_changed:
                    users = filter_users_by_email(username)
                    if len(users) > 0:
                        # a user with the new mail already exist
                        if request.site in users[0].profile.sites.all():  # on same site
                            user_link = reverse("crm-user-details", args=[users[0].pk])
                            error_msg = format_html(
                                'L\'utilisateur <a href="{}">'
                                "{} {}</a>'"
                                " utilise déjà cette adresse email.",
                                user_link,
                                users[0].first_name,
                                users[0].last_name,
                            )
                            form.add_error(
                                "username", django_forms.ValidationError(error_msg)
                            )
                        else:  # on an other site
                            form.add_error(
                                "username",
                                django_forms.ValidationError(
                                    "L'adresse email est déjà utilisée."
                                ),
                            )

                    else:
                        # delete old email address
                        EmailAddress.objects.filter(user=crm_user).delete()

                        # setup new email address
                        crm_user.username = username
                        crm_user.email = username

                if form.is_valid():  # maybe email update threw an error in the meantime
                    # update profile object
                    form.save()

                    # update user object
                    crm_user.first_name = form.cleaned_data.get("first_name")
                    crm_user.last_name = form.cleaned_data.get("last_name")
                    crm_user.save()

                    success_message = (
                        "Les informations de l'utilisateur ont "
                        "été modifiées avec succès."
                    )
                    if email_changed:
                        setup_user_email(request, crm_user, [])
                        send_confirmation_email(request, crm_user)

                    messages.success(request, success_message)
                    return redirect(reverse("crm-user-details", args=[crm_user.id]))
    else:
        form = forms.CRMProfileForm(
            instance=profile,
            initial={
                "username": crm_user.username,
                "first_name": crm_user.first_name,
                "last_name": crm_user.last_name,
            },
        )

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_update.html", locals())


@login_required
def user_deactivate(request, user_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_human_user_or_404(request, user_id)

    if request.method == "POST":
        deactivate_user(crm_user)
        return redirect(reverse("crm-user-details", args=[crm_user.id]))

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_deactivate.html", locals())


@login_required
def user_reactivate(request, user_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_human_user_or_404(request, user_id)

    if request.method == "POST":
        if crm_user.profile.deleted:
            raise BadRequest("Cannot reactivate a deleted user")
        reactivate_user(crm_user)
        return redirect(reverse("crm-user-details", args=[crm_user.id]))

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_reactivate.html", locals())


@login_required
def user_set_advisor(request, user_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_human_user_or_404(request, user_id)
    profile = crm_user.profile

    if request.method == "POST":
        form = forms.CRMAdvisorForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            group = get_group_for_site("advisor", request.site)
            crm_user.groups.add(group)
            return redirect(reverse("crm-user-details", args=[crm_user.id]))
    else:
        form = forms.CRMAdvisorForm(instance=profile)

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_set_advisor.html", locals())


@login_required
def user_unset_advisor(request, user_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_human_user_or_404(request, user_id)
    profile = crm_user.profile

    if request.method == "POST":
        profile.departments.clear()
        group = get_group_for_site("advisor", request.site)
        crm_user.groups.remove(group)
        return redirect(reverse("crm-user-details", args=[crm_user.id]))

    # required by default on crm
    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_unset_advisor.html", locals())


def rich_project_relations(relations, model, site_id):
    relations = (
        relations.prefetch_related(
            Prefetch(
                "project",
                Project._base_manager.select_related("commune")
                .with_perf_prefetch("origin_site", "next_reminder", "owner")
                .annotate(
                    is_current_site=Subquery(
                        Exists(
                            ProjectSite.objects.filter(
                                project=OuterRef("pk"), site=site_id
                            )
                        )
                    ),
                ),
            ),
            "project__project_sites__site",
        )
        .annotate(
            is_deleted=ExpressionWrapper(
                ~Q(project__deleted=None), output_field=BooleanField()
            ),
            is_origin_current_site=Exists(
                ProjectSite.objects.filter(
                    project=OuterRef("project_id"),
                    site=site_id,
                    is_origin=True,
                )
            ),
            is_current_site=Exists(
                ProjectSite.objects.filter(project=OuterRef("project_id"), site=site_id)
            ),
        )
        .order_by(
            "is_deleted",
            "-is_origin_current_site",
            "-is_current_site",
        )
    )
    return relations


@login_required
def user_details(request, user_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_object_or_404(
        User.objects.select_related("profile__organization").prefetch_related(
            "projects_switchtended_per_site", "projectmember_set"
        ),
        pk=user_id,
        profile__sites=request.site,
    )

    group_name = make_group_name_for_site("advisor", request.site)
    crm_user_is_advisor = check_if_advisor(crm_user)
    crm_user_is_staff = is_staff_for_current_site(crm_user)
    crm_user_is_admin = is_admin_for_current_site(crm_user)

    actions = (
        exclude_disabled_plugin_objects(
            crm_user.actor_actions.exclude(
                verb__in=[verbs.Project.REJECTED_BY, verbs.Project.VALIDATED_BY]
            )
            | crm_user.action_object_actions.all(),
            "action_object_content_type",
            "target_content_type",
        )
        .order_by("-timestamp")[:MAX_ACTIVITY_DISPLAY]
        .select_related("action_object_content_type", "target_content_type")
        .prefetch_related(
            GenericPrefetch(
                "actor",
                [
                    User.objects.prefetch_related(
                        Prefetch(
                            "profile",
                            home_models.UserProfile.all.select_related(
                                "organization", "organization__group"
                            ),
                        )
                    )
                ],
            ),
            "action_object",
            GenericPrefetch(
                "target",
                [
                    # _base_manager to actually have all projects for rendering
                    Project._base_manager.select_related("commune"),
                    Site.objects.all(),
                ],
            ),
        )
    )

    user_ct = ContentType.objects.get_for_model(User)

    # Burn notification for this viewed user
    notifications_models.Notification.on_site.unread().filter(
        recipient=request.user, public=False
    ).filter(
        action_object_content_type=user_ct, action_object_object_id=crm_user.pk
    ).mark_all_as_read()

    all_notes = (
        models.Note.on_site.filter(object_id=crm_user.pk, content_type=user_ct)
        .select_related("content_type", "created_by")
        .prefetch_related(
            Prefetch(
                "created_by__profile",
                queryset=home_models.UserProfile.all.select_related(
                    "organization", "organization__group"
                ),
            ),
            "tags",
        )
        .order_by("-updated_on")
    )
    sticky_notes = all_notes.filter(sticky=True)
    notes = all_notes.exclude(sticky=True)

    if not crm_user_is_advisor and not crm_user.is_staff:
        user_project_ids = crm_user.projectmember_set.values_list(
            "project_id", flat=True
        )
        next_user_reminder = (
            reminders_models.Reminder.on_site.filter(
                project_id__in=user_project_ids, sent_on=None
            )
            .order_by("deadline")
            .first()
        )

    user_memberships = rich_project_relations(
        crm_user.projectmember_set, ProjectMember, request.site.id
    )
    user_switchtendings = rich_project_relations(
        crm_user.projects_switchtended_per_site, ProjectSwitchtender, request.site.id
    )

    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_details.html", locals())


@login_required
def user_notifications(request, user_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_object_or_404(User, pk=user_id, profile__sites=request.site)

    search_form = forms.CRMSearchForm()

    notifications = notifications_models.Notification.on_site.filter(
        recipient=crm_user, emailed=True
    )[:100]

    return render(request, "crm/user_notifications.html", locals())


@login_required
def user_reminders(request, user_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_object_or_404(
        User.objects.select_related("profile__organization"),
        pk=user_id,
        profile__sites=request.site,
    )

    search_form = forms.CRMSearchForm()

    sent_reminders = (
        reminders_models.Reminder.on_site.filter(sent_to=crm_user)
        .select_related("project__commune")
        .prefetch_related("transactions")
        .order_by("-deadline")[:100]
    )

    future_reminders = (
        reminders_models.Reminder.on_site.filter(
            project__in=Project.on_site.filter(
                inactive_since__isnull=True,
                projectmember__member=crm_user,
                projectmember__is_owner=True,
            ),
            sent_on=None,
        )
        .select_related("project__commune")
        .prefetch_related("transactions")
        .order_by("-deadline")
    )

    return render(
        request,
        "crm/user_reminders.html",
        context={
            "crm_user": crm_user,
            "search_form": search_form,
            "sent_reminders": sent_reminders,
            "future_reminders": future_reminders,
        },
    )


@login_required
def user_reminder_details(request, user_id, reminder_pk):
    has_perm_or_403(request.user, "use_crm", request.site)

    crm_user = get_object_or_404(User, pk=user_id, profile__sites=request.site)

    reminder = get_object_or_404(
        reminders_models.Reminder, pk=reminder_pk, site=request.site, sent_to=crm_user
    )

    email = None
    if reminder.transactions.count():
        transaction = reminder.transactions.first()
        if transaction:
            email = api.fetch_transaction_content(transaction.transaction_id)

    search_form = forms.CRMSearchForm()

    return render(request, "crm/user_reminder_details.html", locals())


########################################################################
# projects
########################################################################


@login_required
def project_list(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    department_queryset = (
        geomatics.Department.objects.filter(
            code__in=(
                Project.on_site.for_user(request.user)
                .order_by("-created_on", "-updated_on")
                .prefetch_related("commune__department")
                .values_list("commune__department", flat=True)
            )
        )
        | request.user.profile.departments.all()
    ).distinct()

    region_queryset = (
        geomatics.Region.objects.filter(departments__in=department_queryset)
        .prefetch_related("departments")
        .distinct()
        .order_by("name")
    )

    plugin_columns = get_site_plugin_manager(request).hook.crm_project_list_columns(
        request=request
    )

    plugin_filters = get_site_plugin_manager(request).hook.crm_project_list_filters(
        request=request
    )

    context = {
        "regions": list(RegionSerializer(region_queryset, many=True).data),
        "plugin_columns": plugin_columns,
        "plugin_filters": plugin_filters,
        "sort_options": [
            ("-created_on", "Date de dépôt (plus récent en premier)"),
            ("created_on", "Date de dépôt (plus ancien en premier)"),
        ],
        "default_sort": "-created_on",
        "status_options": [
            ("PRE_DRAFT", "Incomplet"),
            ("DRAFT", "A modérer"),
            ("TO_PROCESS", "A traiter"),
            ("READY", "En attente"),
            ("IN_PROGRESS", "En cours"),
            ("DONE", "Traité"),
            ("STUCK", "Interrompu"),
            ("REJECTED", "Rejeté"),
        ],
    }

    return render(request, "crm/project_list.html", context)


@login_required
def project_details(request, project_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    project = get_object_or_404(Project.all_on_site, pk=project_id)

    site_config = request.site_config

    site_origin = project.project_sites.get(is_origin=True)

    project_ct = ContentType.objects.get_for_model(Project)

    user_ct = ContentType.objects.get_for_model(User)

    actions = Action.objects.filter(
        site=request.site, target_content_type=project_ct, target_object_id=project.pk
    )[:MAX_ACTIVITY_DISPLAY]

    conversation_stats = {
        "messages_count": Message.not_deleted.filter(project=project).count(),
        "participants_count": project.members.count() + project.switchtenders.count(),
        "recommendations_count": RecommendationNode.objects.filter(
            message__project=project, message__deleted=None
        ).count(),
        "documents_count": Document.objects.filter(project=project).count(),
    }

    participants = project.members.all()
    participant_ids = list(participants.values_list("id", flat=True))
    participant_notes = models.Note.on_site.filter(
        object_id__in=participant_ids,
        content_type=user_ct,
    ).order_by("-updated_on")

    project_notes = models.Note.on_site.filter(
        object_id=project.pk, content_type=project_ct
    ).order_by("-updated_on")

    project_creation_request = project.project_creation_requests.filter(
        project=project
    ).first()

    sticky_notes = project_notes.filter(sticky=True)

    notes = project_notes.exclude(sticky=True) | participant_notes

    search_form = forms.CRMSearchForm()

    return render(request, "crm/project_details.html", locals())


@login_required
def project_update(request, project_id=None):
    """Update project properties"""
    has_perm_or_403(request.user, "use_crm", request.site)
    project = get_object_or_404(Project.on_site, pk=project_id)

    if request.method == "POST":
        form = forms.CRMProjectForm(request.POST)
        if form.is_valid():
            if "notifications" in form.cleaned_data:
                project.muted = not form.cleaned_data["notifications"]
            if "statistics" in form.cleaned_data:
                project.exclude_stats = not form.cleaned_data["statistics"]
            project.save()
            next_url = request.POST.get("next", "")
            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
    else:
        form = forms.CRMProjectForm(
            initial={
                "statistics": not project.exclude_stats,
                "notifications": not project.muted,
            }
        )

    search_form = forms.CRMSearchForm()

    return render(request, "crm/project_update.html", locals())


@login_required
def project_delete(request, project_id=None):
    """Delete project"""
    has_perm_or_403(request.user, "use_crm", request.site)
    project = get_object_or_404(Project.on_site, pk=project_id)
    if request.method == "POST":
        delete_project(project)
        return redirect("crm-project-list")
    return render(request, "crm/project_delete.html", locals())


@login_required
def project_undelete(request, project_id=None):
    """Undelete project"""
    has_perm_or_403(request.user, "use_crm", request.site)
    project = get_object_or_404(Project.deleted_on_site, pk=project_id)
    if request.method == "POST":
        project.deleted = None
        project.save()
        return redirect("crm-project-list")
    return render(request, "crm/project_undelete.html", locals())


@login_required
@require_http_methods(["POST"])
def project_toggle_annotation(request, project_id=None):
    has_perm_or_403(request.user, "use_crm", request.site)

    project = get_object_or_404(Project.on_site, pk=project_id)

    site_config = request.site_config

    form = forms.ProjectAnnotationForm(request.POST)
    if form.is_valid():
        tag = form.cleaned_data.get("tag")
        # check if the tag is authorized by the site configuration
        if tag in site_config.crm_available_tags.values_list("name", flat=True):
            annotation, _ = models.ProjectAnnotations.objects.get_or_create(
                project=project, site=request.site
            )
            if tag in annotation.tags.names():
                annotation.tags.remove(tag)
            else:
                annotation.tags.add(tag)

    url = reverse("crm-project-details", args=[project.id])
    return redirect(url)


########################################################################
# resources
########################################################################


@login_required
def resource_list(request):
    # has_perm_or_403(request.user, "use_crm", request.site)
    has_perm_or_403(request.user, "manage_resources", request.site)

    departments = list(geomatics.Department.objects.values("code", "name"))

    category_options = list(Category.on_site.order_by("name").values_list("id", "name"))

    sort_options = [
        ("-created_on", "Date de création (plus récente en première)"),
        ("created_on", "Date de création (plus ancienne en première)"),
        ("-nb_uses", "Nombre d'utilisation (plus utilisée en première)"),
        ("nb_uses", "Nombre d'utilisation (moins utilisée en première)"),
        ("-expires_on", "Date d'expiration (plus récente en première)"),
        ("expires_on", "Date d'expiration (plus ancienne en première)"),
    ]
    default_sort = "-created_on"

    status_options = [
        ("0", "Brouillon"),
        ("1", "À relire"),
        ("2", "Publié"),
    ]

    context = {
        "departments": departments,
        "category_options": category_options,
        "sort_options": sort_options,
        "default_sort": default_sort,
        "status_options": status_options,
    }

    return render(request, "crm/resource_list.html", context)


def handle_create_note_for_object(
    request, the_object, return_view_name, return_update_view_name
):
    if request.method == "POST":
        form = forms.CRMNoteForm(request.POST)
        if form.is_valid():
            note = form.save(commit=False)
            note.related = the_object
            note.created_by = request.user
            note.site = request.site
            note.save()
            form.save_m2m()
            return note, redirect(reverse(return_view_name, args=(the_object.pk,)))
    else:
        form = forms.CRMNoteForm()

    return None, render(request, "crm/note_create.html", locals())


@login_required
def create_note_for_user(request, user_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    user = get_object_or_404(User, pk=user_id)
    if request.site not in user.profile.sites.all():
        raise Http404()

    note, response = handle_create_note_for_object(
        request, user, "crm-user-details", "crm-user-note-update"
    )

    # FIXME check that user.profile has any meaning or remove
    # FIXME if user.profile has no meaning move notification into handle
    if note and user.profile:
        notify_note_creation(request, note, user)

    return response


@login_required
def create_note_for_project(request, project_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    project = get_object_or_404(Project.on_site, pk=project_id)

    note, response = handle_create_note_for_object(
        request, project, "crm-project-details", "crm-project-note-update"
    )

    if note:
        notify_note_creation(request, note, project)

    return response


@login_required
def create_note_for_organization(request, organization_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    qs = get_queryset_for_site_organizations(request.site)
    organization = get_object_or_404(qs, pk=organization_id)

    note, response = handle_create_note_for_object(
        request,
        organization,
        "crm-organization-details",
        "crm-organization-note-update",
    )

    if note:
        notify_note_creation(request, note, organization)

    return response


def notify_note_creation(request, note, target):
    """Notify crm users of new note creation"""
    action.send(
        request.user,
        verb=verbs.CRM.NOTE_CREATED,
        action_object=note,
        target=target,
    )
    return


def update_note_for_object(request, note, return_view_name):
    if request.method == "POST":
        form = forms.CRMNoteForm(request.POST, instance=note)
        if form.is_valid():
            note = form.save(commit=False)
            note.updated_on = timezone.now()
            note.save()
            form.save_m2m()
            return redirect(reverse(return_view_name, args=(note.related.pk,)))
    else:
        form = forms.CRMNoteForm(instance=note)

    return render(request, "crm/note_update.html", locals())


@login_required
def update_note_for_user(request, user_id, note_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    user = get_object_or_404(User, pk=user_id)
    if request.site not in user.profile.sites.all():
        raise Http404()

    user_ct = ContentType.objects.get_for_model(user)
    note = get_object_or_404(
        models.Note.on_site,
        site=request.site,
        object_id=user_id,
        content_type=user_ct,
        pk=note_id,
    )

    return update_note_for_object(request, note, "crm-user-details")


@login_required
def update_note_for_project(request, project_id, note_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    project = get_object_or_404(Project.on_site, pk=project_id)
    project_ct = ContentType.objects.get_for_model(project)
    note = get_object_or_404(
        models.Note.on_site,
        site=request.site,
        object_id=project_id,
        content_type=project_ct,
        pk=note_id,
    )

    return update_note_for_object(request, note, "crm-project-details")


@login_required
def update_note_for_organization(request, organization_id, note_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    qs = get_queryset_for_site_organizations(request.site)
    organization = get_object_or_404(qs, pk=organization_id)

    organization_ct = ContentType.objects.get_for_model(organization)
    note = get_object_or_404(
        models.Note.on_site,
        site=request.site,
        object_id=organization_id,
        content_type=organization_ct,
        pk=note_id,
    )

    return update_note_for_object(request, note, "crm-organization-details")


@login_required
def crm_list_recommendation_without_resources(request):
    """Return a page containing all recommendations with no resource attached"""
    has_perm_or_403(request.user, "use_crm", request.site)

    search_form = forms.CRMSearchForm()

    recommendations = (
        Task.on_site.filter(public=True, resource=None)
        .exclude(project__exclude_stats=True)
        .select_related("project__commune", "created_by")
        .order_by("-created_on", "project")
    )

    return render(request, "crm/reco_without_resources.html", locals())


def make_low_reach_project_query(
    request, days=15, status_filter="all", mine_only=False, search_q=""
):
    qs = (
        Project.on_site.filter(
            project_sites__status__in=("READY", "IN_PROGRESS", "DONE"),
            project_sites__site=request.site,
        )
        .annotate(
            reco_total=Count(
                "tasks",
                filter=Q(tasks__public=True, tasks__deleted=None),
                distinct=True,
            ),
            reco_read=Count(
                "tasks",
                filter=Q(tasks__public=True, tasks__visited=True, tasks__deleted=None),
                distinct=True,
            ),
        )
        .exclude(reco_total=0)
        .annotate(
            reco_read_ratio=ExpressionWrapper(
                Cast(F("reco_read"), FloatField()) / F("reco_total") * Value(100.0),
                output_field=FloatField(),
            ),
            last_reco_at=Max("tasks__created_on", filter=Q(tasks__public=True)),
            last_public_msg_at=Max(
                "public_messages__created",
                filter=Q(public_messages__posted_by__in=F("members__id")),
            ),
            has_task_status=Exists(
                Task.objects.filter(
                    project=OuterRef("pk"),
                    public=True,
                ).exclude(status=Task.PROPOSED)
            ),
            has_impact_tags=Exists(
                models.ProjectAnnotations.objects.filter(
                    project=OuterRef("pk"),
                    site=request.site,
                    tags__isnull=False,
                )
            ),
        )
    )

    # last member activity in days. days == 0 means "Tout", ie no time limit
    if days:
        cutoff_date = datetime.now() - timedelta(days=days)
        qs = qs.filter(last_members_activity_at__lte=cutoff_date)

    # The status filters are independent dimensions:
    # - "no_reaction" is engagement-based (no public message, no task status
    #   other than "proposé", no impact tag),
    # - "zero_read" and "low_read" only depend on the number of read
    #   recommendations, regardless of any engagement,
    # - "all" is the union of the three filters above (the default).
    # A projet has engagement if a member posted a public message, if at least
    # one task has a status other than "proposé", or if it has an impact tag.
    has_engagement = (
        Q(last_public_msg_at__isnull=False)
        | Q(has_task_status=True)
        | Q(has_impact_tags=True)
    )
    # A project barely read its recommendations if none were read, or if only
    # one was read but there are more than 2 recommendations in total.
    barely_read = Q(reco_read=0) | Q(reco_read=1, reco_total__gt=2)

    # Single source of truth for the displayed status badge, following the same
    # priority as the HTML table and the CSV export: "0 reco lue" > "recos non
    # lues" > "aucune réaction". Consumed by both the template and the CSV via
    # LOW_REACH_STATUS_OPTIONS, so the status is computed once and only read
    # afterwards.
    qs = qs.annotate(
        status_key=Case(
            When(reco_read=0, then=Value("zero_read")),
            When(barely_read, then=Value("low_read")),
            When(~has_engagement, then=Value("no_reaction")),
            default=Value(None),
            output_field=CharField(),
        )
    )
    qs = (
        qs.filter(status_key__isnull=False)
        if status_filter == "all"
        else qs.filter(status_key__in=["low_read", "zero_read"])
        if status_filter == "low_read"
        else qs.filter(status_key=status_filter)
    )

    if mine_only:
        qs = qs.filter(switchtenders=request.user)

    if search_q:
        qs = qs.filter(
            Q(name__icontains=search_q)
            | Q(commune__name__icontains=search_q)
            | Q(members__profile__organization__name__icontains=search_q)
        )

    return (
        qs.select_related("commune")
        .prefetch_related(
            "tasks",
            "public_messages",
            "switchtenders__profile__organization",
            "crm_annotations__tags",
        )
        .with_perf_prefetch("owner")
        .order_by("-last_members_activity_at")
        .distinct()
    )


# Status filters offered on the low-reach page, in display order. Drives both the
# selected badge and the <select> options in the template, so labels/titles live
# in one place.
LOW_REACH_STATUS_OPTIONS = [
    {
        "value": "all",
        "label": "Tous",
        "title": "Tous les dossiers à relancer",
        "variant": "info",
    },
    {
        "value": "no_reaction",
        "label": "Aucune réaction",
        "title": "Pas de statut sur recommandation, de message du demandeur ou de tag d'impact",
        "variant": "info",
    },
    {
        "value": "zero_read",
        "label": "Recos non lues",
        "label_filter": "0 reco lue",
        "title": "Aucune recommandation n'a été lue",
        "variant": "warning",
    },
    {
        "value": "low_read",
        "label": "Recos non lues",
        "title": "Aucune ou une seule recommandation a été lue",
        "variant": "warning",
    },
]


def _parse_low_reach_params(request):
    """Extract and validate filter params from request GET for low-reach views."""
    try:
        days = int(request.GET.get("days", 15))
    except ValueError:
        days = 15

    status_filter = request.GET.get("status", "all")
    if status_filter not in [opt["value"] for opt in LOW_REACH_STATUS_OPTIONS]:
        status_filter = "all"

    mine_only = bool(request.GET.get("mine"))
    search_q = request.GET.get("q", "").strip()

    return days, status_filter, mine_only, search_q


@login_required
def crm_list_projects_with_low_reach(request):
    """List projects that don't get a good impact"""
    has_perm_or_403(request.user, "use_crm", request.site)

    days, status_filter, mine_only, search_q = _parse_low_reach_params(request)

    low_reach_projects = make_low_reach_project_query(
        request,
        days=days,
        status_filter=status_filter,
        mine_only=mine_only,
        search_q=search_q,
    )

    paginator = Paginator(low_reach_projects, 25)
    total_count = paginator.count
    page_number = request.GET.get("page") or 1
    page_obj = paginator.get_page(page_number)

    return render(
        request,
        "crm/projects_low_reach.html",
        {
            "low_reach_projects": page_obj.object_list,
            "page_obj": page_obj,
            "total_count": total_count,
            "days": days,
            "status_filter": status_filter,
            "status_options": LOW_REACH_STATUS_OPTIONS,
            "mine_only": mine_only,
            "search_q": search_q,
        },
    )


def _referent_csv_fields(owner):
    """Referent columns for the low-reach CSV export, keyed by fieldname."""
    if not owner:
        # empty columns
        return dict.fromkeys(
            (
                "referent_prenom",
                "referent_nom",
                "referent_organisation",
                "referent_telephone",
                "referent_email",
                "referent_fonction",
            ),
            "",
        )

    profile = getattr(owner, "profile", None)
    organization = profile.organization if profile else None
    return {
        "referent_prenom": owner.first_name,
        "referent_nom": owner.last_name,
        "referent_organisation": organization.name if organization else "",
        "referent_telephone": (
            profile.phone_no.as_international if profile and profile.phone_no else ""
        ),
        "referent_email": owner.email,
        "referent_fonction": profile.organization_position if profile else "",
    }


@login_required
def crm_projects_with_low_reach_as_csv(request):
    """Export projects that don't get a good impact in CSV"""
    has_perm_or_403(request.user, "use_crm", request.site)

    days, status_filter, mine_only, search_q = _parse_low_reach_params(request)

    low_reach_projects = make_low_reach_project_query(
        request,
        days=days,
        status_filter=status_filter,
        mine_only=mine_only,
        search_q=search_q,
    )

    timestamp = datetime.today().strftime("%Y-%m-%d-%H%M%S")

    content_disposition = f'attachment; filename="projets-a-relancer-{timestamp}.csv"'

    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": content_disposition},
    )

    fieldnames = [
        "nom_dossier",
        "commune",
        "insee",
        "conseillers",
        "recos_lues",
        "recos_total",
        "derniere_activite",
        "derniere_reco",
        "statut",
        "referent_prenom",
        "referent_nom",
        "referent_organisation",
        "referent_telephone",
        "referent_email",
        "referent_fonction",
    ]
    writer = csv.DictWriter(response, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
    writer.writeheader()

    # Uppercase labels keyed by the status_key annotation computed in the query.
    status_labels = {
        opt["value"]: opt["label"].upper() for opt in LOW_REACH_STATUS_OPTIONS
    }

    for project in low_reach_projects:
        writer.writerow(
            {
                "nom_dossier": project.name,
                "commune": project.commune.name,
                "insee": project.commune.insee,
                "conseillers": ", ".join(
                    a.get_full_name() for a in project.switchtenders.all()
                ),
                "recos_lues": project.reco_read,
                "recos_total": project.reco_total,
                "derniere_activite": project.last_members_activity_at,
                "derniere_reco": project.last_reco_at or "",
                "statut": status_labels.get(project.status_key, ""),
                **_referent_csv_fields(project.owner),
            }
        )

    return response


@login_required
def crm_list_tags(request):
    """Return a page containing all tags with their count"""
    has_perm_or_403(request.user, "use_crm", request.site)

    search_form = forms.CRMSearchForm()

    tags = compute_tag_occurences(request.site)
    return render(request, "crm/tagcloud.html", locals())


def compute_tag_occurences(site):
    """FIXME Looks like we're missing some filter (such as Project state)"""
    project_tags = dict(
        (tag["name"], tag["occurrences"])
        for tag in (
            models.ProjectAnnotations.tags.filter(projectannotations__site=site)
            .distinct()
            .values("name")
            .annotate(occurrences=Count("projectannotations", distinct=True))
        )
    )

    note_tags = dict(
        (tag["name"], tag["occurrences"])
        for tag in (
            models.Note.tags.filter(note__site=site)
            .distinct()
            .values("name")
            .annotate(occurrences=Count("note", distinct=True))
        )
    )

    tags = Counter(**project_tags) + Counter(**note_tags)
    return OrderedDict(sorted(tags.items()))


def compute_topics_occurences(site):
    project_topics = defaultdict(
        list,
        (
            (topic.name, list(topic.projects.all()))
            for topic in (
                Topic.objects.filter(projects__sites=site, projects__deleted=None)
                .prefetch_related("projects__commune")
                .distinct()
            )
        ),
    )

    task_topics = defaultdict(
        list,
        (
            (topic.name, list(topic.tasks.all()))
            for topic in (
                Topic.objects.filter(tasks__site=site, tasks__deleted=None)
                .prefetch_related("tasks__project__commune")
                .distinct()
            )
        ),
    )

    topics = {}
    for key in project_topics.keys() | task_topics.keys():
        topics[key] = (
            len(project_topics[key]) + len(task_topics[key]),
            len(project_topics[key]),
            len(task_topics[key]),
            project_topics[key],
            task_topics[key],
        )

    return OrderedDict(sorted(topics.items()))


@login_required
def crm_list_topics(request):
    """Return a page containing all topics with their count and attached objects"""
    has_perm_or_403(request.user, "use_crm", request.site)

    search_form = forms.CRMSearchForm()

    topics = compute_topics_occurences(request.site)
    topics_wc = OrderedDict(sorted((key, value[0]) for key, value in topics.items()))

    return render(request, "crm/topics.html", locals())


@login_required
def crm_list_topics_as_csv(request):
    """Return a CSV containing all topics with their count and attached objects"""
    has_perm_or_403(request.user, "use_crm", request.site)

    topics = compute_topics_occurences(request.site)

    today = datetime.today().date()

    content_disposition = (
        f'attachment; filename="topics-for-projects-and-recos-{today}.csv"'
    )
    response = HttpResponse(
        content_type="text/csv",
        headers={
            "Content-Disposition": content_disposition,
        },
    )

    fieldnames = [
        "topic",
        "usage_count",
        "usage_count_by_project",
        "usage_count_by_task",
        "project_ids",
        "reco_ids",
    ]
    writer = csv.DictWriter(response, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
    writer.writeheader()

    for name, usage in topics.items():
        writer.writerow(
            {
                "topic": name,
                "usage_count": usage[0],
                "usage_count_by_project": usage[1],
                "usage_count_by_task": usage[2],
                "project_ids": [project.pk for project in usage[3]],
                "reco_ids": [task.pk for task in usage[4]],
            }
        )

    return response


@login_required
def project_list_by_tags(request):
    """Return a page containing for each tag the projects using it"""
    has_perm_or_403(request.user, "use_crm", request.site)

    tags = (
        Project.tags.filter(project__sites=request.site, project__exclude_stats=False)
        .annotate(Count("project", distinct=True))
        .order_by("-project__count")
        .distinct()
    )

    search_form = forms.CRMSearchForm()

    return render(
        request,
        "crm/tags_for_projects.html",
        context={
            "tags": tags,
            "search_form": search_form,
        },
    )


@login_required
def project_list_by_tags_as_csv(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    tags = (
        Project.tags.filter(project__sites=request.site)
        .exclude(project__exclude_stats=True)
        .annotate(Count("project", distinct=True))
        .order_by("-project__count")
        .distinct()
    )

    today = datetime.today().date()

    content_disposition = f'attachment; filename="tags-for-projects-{today}.csv"'
    response = HttpResponse(
        content_type="text/csv",
        headers={
            "Content-Disposition": content_disposition,
        },
    )

    fieldnames = [
        "tag",
        "usage_count",
        "project_ids",
        "project_names",
    ]
    writer = csv.DictWriter(response, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
    writer.writeheader()

    for tag in tags:
        projects = Project.on_site.filter(tags__name=tag.name).order_by("name")
        writer.writerow(
            {
                "tag": tag.name,
                "usage_count": tag.project__count,
                "project_ids": list(projects.values_list(flat=True)),
                "project_names": ", ".join([f'"{p.name}"' for p in projects]),
            }
        )

    return response


@login_required
def projects_activity_feed(request):
    has_perm_or_403(request.user, "use_crm", request.site)

    ctype = ContentType.objects.get_for_model(Project)

    # arbitrary enough
    actions = site_projects_action_stream(request.site)[:500]

    search_form = forms.CRMSearchForm()

    return render(request, "crm/projects_activity_feed.html", locals())


################
# Project Handover to another Site
################


@login_required
def project_site_handover(request, project_id):
    has_perm_or_403(request.user, "use_crm", request.site)

    project = get_object_or_404(
        Project,
        Q(project_sites__site=request.site) & ~Q(project_sites__status="DRAFT"),
        pk=project_id,
    )

    available_sites = (
        (Site.objects.filter(configuration__accept_handover=True) | project.sites.all())
        .distinct()
        .order_by("name")
    )

    if request.method == "POST":
        form = forms.ProjectHandover(request.POST)
        if form.is_valid():
            site = form.cleaned_data["site"]

            project.project_sites.create(
                site=site,
                sent_by=request.user,
                sent_from=request.site,
                is_origin=False,
                status="DRAFT",
            )

            onboarding_utils.notify_new_project(
                site=site, project=project, owner=project.owner
            )

            messages.add_message(
                request,
                messages.SUCCESS,
                f"Le dossier {project.name} a bien été proposé au portail '{site.name}'",
            )

            return redirect(reverse("crm-project-handover", args=(project.pk,)))

    return render(request, "crm/project_site_handover.html", locals())


########################################################################
# RSS Feeds
########################################################################


class LatestNotesFeed(AuthenticatedFeed):
    title = "Dernières notes de CRM"
    link = "/crm/feed"
    description = "Dernières notes"

    def has_permission(self, request):
        return has_perm(request.user, "sites.use_crm", request.site)

    def items(self):
        return models.Note.on_site.order_by("-updated_on", "-created_on")[:20]

    def item_title(self, item):
        result = ""

        if item.kind:
            result = f"#{item.get_kind_display()} // "

        if item.title:
            result = f"{result}{item.title} - "

        return f"{result}{item.related}"

    def item_description(self, item):
        return item.content

    def item_link(self, item):
        return item.get_absolute_url()

    def item_pubdate(self, item):
        return item.created_on

    def item_updateddate(self, item):
        return item.updated_on


# eof
