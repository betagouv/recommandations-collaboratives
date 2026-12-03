# encoding: utf-8

"""
Views for projects application

author  : raphael.marvie@beta.gouv.fr,guillaume.libersat@beta.gouv.fr
created : 2021-05-26 15:56:20 CEST
"""

from __future__ import annotations

from copy import copy

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.db.models import Count, F, OuterRef, Prefetch, Q, QuerySet, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from notifications import models as notifications_models
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.generics import (
    CreateAPIView,
    GenericAPIView,
    ListCreateAPIView,
)
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from recoco import verbs
from recoco.apps.api_keys.authentication import WITH_SERVICE_API_KEY
from recoco.apps.api_keys.permissions import IsServiceAPIKey
from recoco.apps.conversations.permissions import BaseConversationPermission
from recoco.apps.plugins.manager import get_site_plugin_manager
from recoco.rest_api.filters import (
    TagsFilterbackend,
    VectorSearchFilter,
    WatsonSearchFilter,
)
from recoco.rest_api.pagination import (
    LargeResultsSetPagination,
    StandardResultsSetPagination,
)
from recoco.utils import (
    get_group_for_site,
    has_perm,
    has_perm_or_403,
)

from .. import models, signals
from ..filters import (
    DefaultNoDeletedFilter,
    DepartmentsFilter,
    PluginLookupsFilter,
    ProjectActivityFilter,
    ProjectAssignedToUserFilter,
    ProjectSiteStatusFilter,
)
from ..serializers import (
    DocumentSerializer,
    NewDocumentSerializer,
    NewProjectSerializer,
    ProjectForListSerializer,
    ProjectLocationSerializer,
    ProjectOwnerSerializer,
    ProjectParticipantRoleSerializer,
    ProjectParticipantSerializer,
    ProjectSiteSerializer,
    TopicSerializer,
    UserProjectSerializer,
    UserProjectStatusForListSerializer,
    UserProjectStatusSerializer,
)
from ..utils import delete_project, get_roles, remove_participant, remove_role

########################################################################
# Project API
########################################################################


class CanListProjects(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.list_projects", request.site)


class CanCreateProjects(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.create_projects", request.site)


class CanDeleteProjects(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.delete_projects", request.site)


class CanManageProjectParticipants(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.manage_project_participants", request.site)


class ProjectDetail(
    GenericAPIView
):  # NB : interfaces are not completely respected due to legacy, cf #2077
    """Retrieve, update or delete a project

    `GET` and `PATCH` are for people only, a service API key being refused.

    `DELETE` marks the project as deleted (a soft delete): nothing is removed
    from the database, as when it is deleted from the site administration. A
    project already deleted is not found, so its deletion date is kept. The
    caller needs the `sites.delete_projects` permission on the current site,
    and must authenticate with a service API key: only bots may delete
    projects this way, not even staff, site admins or superusers, who delete
    them from the site administration.
    """

    authentication_classes = WITH_SERVICE_API_KEY
    serializer_class = UserProjectSerializer
    # todo filter should not be necessary after cleaning recoco_sync 2122
    filter_backends = [DefaultNoDeletedFilter]

    def get_permissions(self):
        if self.request.method == "DELETE":
            perm_class = IsServiceAPIKey & CanDeleteProjects
        else:
            common_perm = permissions.IsAuthenticated
            # bots can neither read nor update a project
            human_perm = ~IsServiceAPIKey

            perm_class = common_perm & human_perm
        return [perm_class()]

    def get_object(self, project_id):
        try:
            return (
                (
                    self.filter_queryset(self.get_queryset()).prefetch_related(
                        Prefetch(
                            "switchtenders",
                            User.objects.select_related(
                                "profile",
                                "profile__organization",
                                "profile__organization__group",
                            ),
                        ),
                        "project_sites",
                        "tags",
                        "project_creation_requests",
                        "topics",
                    )
                )
                .with_perf_prefetch("owner")
                .get(pk=project_id)
            )
        except models.Project.DoesNotExist as exc:
            raise Http404 from exc

    def get_queryset(self):
        # todo all_on_site should not be necessary after cleaning recoco_sync 2122
        return models.Project.all_on_site.with_site_status().select_related(
            "commune__department__region",
        )

    def get(self, request, project_id, format=None):
        p = self.get_object(project_id)
        has_perm(request.user, "list_projects", request.site) or has_perm_or_403(
            request.user, "view_project", p
        )
        context = {"request": request}
        serializer = UserProjectSerializer(p, context=context)
        return Response(serializer.data)

    def patch(self, request, project_id, format=None):
        p = self.get_object(project_id)

        # The minimal perm required to allow a PATCH
        has_perm_or_403(request.user, "projects.change_location", p)
        context = {"request": request, "view": self, "format": format}

        # Only advisors/observers hold `change_project` (and, together with
        # it, `use_project_tags` -> see `ADVISOR_PERMISSIONS`).
        # Collaborators, draft or not, only hold `change_location`.
        write_serializer_class = (
            UserProjectSerializer
            if has_perm(request.user, "projects.change_project", p)
            else ProjectLocationSerializer
        )
        write_serializer = write_serializer_class(
            p, context=context, data=request.data, partial=True
        )
        if write_serializer.is_valid():
            # old = copy(p)
            write_serializer.save()
            # if new:
            #     signals.project_project_updated.send(
            #         sender=self, old_one=old, new_one=new
            #     )
            return Response(UserProjectSerializer(p, context=context).data)
        return Response(write_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, project_id, format=None):
        project = get_object_or_404(models.Project.on_site, pk=project_id)
        if project.sites.count() > 1:
            raise ValidationError("This project is used by several sites.")
        delete_project(project)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectListCreate(ListCreateAPIView):
    """List the projects of the user, or create a project on the current site

    `GET` lists the projects visible to the authenticated user. A bot needs
    the `sites.list_projects` permission on the current site, and then sees
    the projects of the site as a person holding it would.

    `POST` creates a project on the current site.

    The project is recorded as submitted by its owner, and skips moderation:
    it is created already validated, and no one is notified of its
    submission.

    The required fields are those of the onboarding form: `name`,
    `description`, `insee`, `postcode` and `owner_email`. Three of them differ
    from the other project endpoints:

    - `insee` and `postcode`: the commune is given by its INSEE code and its
      postcode rather than as a primary key, since an INSEE code can cover
      several postcodes. A pair that matches no commune is rejected with a
      `400`.
    - `owner_email`: the owner is given as an email address, which must be the
      one of an existing account of the current site; the user is then assigned
      to the project as its owner.

    They are write-only: the created project is returned with its full
    `commune` representation, and without the owner email.

    The `location` address is optional, as are `latitude` and `longitude`,
    which have to be given together.

    The `status` of the project on the current site can be given, and defaults
    to `TO_PROCESS`, which is the status of a project that has been validated
    but not yet processed.

    No account is ever created: an unknown email, or the one of an account of
    another site, of a disabled account or of a bot, is rejected with a `400`.

    The project history records who validated the project and that its owner
    joined it.

    The caller needs the `sites.create_projects` permission on the current
    site, and must authenticate with a service API key: only bots may create
    projects this way, not even site admins or superusers. No site group holds
    the permission, it is granted per site to bots.
    """

    authentication_classes = WITH_SERVICE_API_KEY
    pagination_class = StandardResultsSetPagination
    filter_backends = [
        TagsFilterbackend,
        WatsonSearchFilter,
        DepartmentsFilter,
        ProjectActivityFilter,
        ProjectSiteStatusFilter,
        ProjectAssignedToUserFilter,
        PluginLookupsFilter,
        # todo filter should not be necessary after cleaning recoco_sync 2122
        DefaultNoDeletedFilter,
    ]

    def get_permissions(self):
        if self.request.method == "POST":
            perm_class = IsServiceAPIKey & CanCreateProjects
        else:
            common_perm = permissions.IsAuthenticated
            # people see the projects they are given access to
            bot_perm = CanListProjects
            # bots need the permission to list the projects of the site
            human_perm = ~IsServiceAPIKey

            perm_class = common_perm & (human_perm | bot_perm)
        return [perm_class()]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return NewProjectSerializer
        return ProjectForListSerializer

    def get_queryset(self):
        return (
            # todo all_on_site should not be necessary after cleaning recoco_sync 2122
            models.Project.all_on_site.for_user(self.request.user)
            .order_by("-created_on", "-updated_on")
            .annotate(
                project_site_status=Subquery(
                    models.ProjectSite.objects.filter(
                        project_id=OuterRef("pk"), site=self.request.site
                    ).values("status")
                )
            )
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        pm = get_site_plugin_manager(self.request)
        extra_fields = []
        for fields in pm.hook.crm_project_list_extra_serializer_fields(
            request=self.request
        ):
            extra_fields.extend(fields)
        context["plugin_extra_fields"] = extra_fields
        return context

    def list(self, request, *args, **kwargs):
        queryset = (
            self.filter_queryset(self.get_queryset())
            .prefetch_related(
                Prefetch(
                    "switchtenders",
                    User.objects.select_related(
                        "profile",
                        "profile__organization",
                        "profile__organization__group",
                    ),
                ),
                "project_sites",
                "tags",
                "topics",
                "members",
                "project_creation_requests",
            )
            .with_perf_prefetch("owner")
            .select_related(
                "commune__department__region",
            )
        )

        # Apply plugin queryset annotations (e.g. realisations_count)
        pm = get_site_plugin_manager(request)
        plugin_annotations = {}
        for p_annotations in pm.hook.crm_project_list_annotations(request=request):
            plugin_annotations.update(p_annotations)
        if plugin_annotations:
            queryset = queryset.annotate(**plugin_annotations)

        # Paginate the queryset
        page = self.paginate_queryset(queryset)
        if page is not None:
            # Convert paginated queryset to list for _update_the_site_projects
            projects = self._update_the_site_projects(
                queryset=page, site=request.site, user=request.user
            )
            serializer = self.get_serializer(projects, many=True)
            return self.get_paginated_response(serializer.data)

        # Fallback if pagination is not configured
        projects = self._update_the_site_projects(
            queryset=queryset, site=request.site, user=request.user
        )
        serializer = self.get_serializer(projects, many=True)
        return Response(serializer.data)

    def _update_the_site_projects(
        self, queryset: QuerySet[models.Project], site: Site, user: User
    ) -> list[models.Project]:
        """Returns the complete project list of site for advisor user

        Here we face a n+1 fetching problem that happens at multiple levels
        implying an explosition of requests
        The intent is to fetch each kind of objects in one request and then to
        reattach the information to the appropriate object.
        """
        projects = list(queryset)

        ids = [p.id for p in projects]

        # fetch all related site project switchtender to annotate furthemore the project
        switchtendering = {
            ps["project_id"]: ps["is_observer"]
            for ps in models.ProjectSwitchtender.objects.filter(
                site=site, switchtender=user, project_id__in=ids
            ).values("project_id", "is_observer")
        }

        # update project statuses with the right project and switchtendering statuses
        for p in projects:
            p.is_switchtender = p.id in switchtendering
            p.is_observer = switchtendering.get(p.id, False)

        # associate related notification to their projects
        self._update_projects_with_their_notifications(site, user, projects)

        return projects

    def _update_projects_with_their_notifications(self, site, user, projects):
        """Fetch all the related notifications and associate them w/ their projects"""

        project_ct = ContentType.objects.get_for_model(models.Project)

        advisor_group = get_group_for_site("advisor", site)
        advisors = [
            int(advisor)
            for advisor in advisor_group.user_set.values_list("id", flat=True)
        ]

        unread_notifications = (
            notifications_models.Notification.on_site.filter(recipient=user)
            .filter(target_content_type=project_ct.pk)
            .unread()
            .order_by("target_object_id")
        )

        # fetch the related notifications
        all_unread_notifications = (
            unread_notifications.values(project_id=F("target_object_id"))
            .annotate(count=Count("id", distinct=True))
            .annotate(
                unread_public_messages=Count(
                    "id", filter=Q(verb=verbs.Conversation.POST_MESSAGE)
                )
            )
            .annotate(
                unread_private_messages=Count(
                    "id", filter=Q(verb=verbs.Conversation.PRIVATE_MESSAGE)
                )
            )
            .annotate(
                new_recommendations=Count(
                    "id", filter=Q(verb=verbs.Recommendation.CREATED)
                )
            )
        )
        notifications = {n["project_id"]: n for n in all_unread_notifications}

        # Specific request for collaborator activity as it relies on exclusion
        collaborator_activity = (
            unread_notifications.exclude(actor_object_id__in=advisors)
            .values(project_id=F("target_object_id"))
            .annotate(activity=Count("id", disctint=True))
        )
        collaborators = {n["project_id"]: n["activity"] for n in collaborator_activity}

        # the empty dict is going to be used read only, so sharing same object
        empty = {
            "count": 0,
            "has_collaborator_activity": False,
            "unread_public_messages": 0,
            "unread_private_messages": 0,
            "new_recommendations": 0,
        }

        # for each project associate the corresponding notifications
        for p in projects:
            p.notifications = notifications.get(str(p.id), empty)
            active = bool(collaborators.get(str(p.id)))
            p.notifications["has_collaborator_activity"] = active


class ProjectParticipantsMixin:
    """Give the project of the url to the participant views and serializers

    Only bots may manage the participants of a project: the caller needs the
    `sites.manage_project_participants` permission on the current site, and must
    authenticate with a service API key. No site group holds the permission,
    it is granted per site to bots.
    """

    authentication_classes = WITH_SERVICE_API_KEY
    permission_classes = [IsServiceAPIKey, CanManageProjectParticipants]

    project: models.Project

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        # a project of another site answers a 404 before the data is checked
        self.project = get_object_or_404(
            models.Project.on_site, pk=self.kwargs["project_id"]
        )


class ProjectParticipantList(ProjectParticipantsMixin, CreateAPIView):
    """List the participants of a project, collaborators and advisors, or attach one

    `GET` lists the participants to the project, each one once, with an
    `email`, the `roles` they hold on the project, and an `is_owner` flag,
    true only for the owner of the project.
    The owner comes first, the others being ordered by username. Someone can
    be both collaborator and advisor. Only the advisors of the current site are
    listed.

    `POST` attaches someone to the project. The person is given by email, in
    the `email` field, and must already have an account on the current site.
    The `role` field says how it is attached to the project:

    - `COLLABORATOR`: a collaborator, member of the project team;
    - `SWITCHTENDER`: an advisor, who follows the project for the site.

    The attachment is immediate: unlike an invitation, no email is sent and
    there is nothing to accept. It answers a `201` when the person gets the
    role, and a `200` when they already held it on this project, which is then
    a no-op.

    An unknown email, or the one of an account of another site, of a disabled
    account or of a bot, is rejected with a `400`. The project history records
    that the person joined, the first time they get the role.

    The project has to be one of the current site, and the caller needs the
    `sites.manage_project_participants` permission on that site, and must
    authenticate with a service API key: only bots may manage the participants of
    a project. No site group holds the permission, it is granted per site to
    bots.
    """

    def get_serializer_class(self):
        if self.request.method == "GET":
            return ProjectParticipantSerializer
        return ProjectParticipantRoleSerializer

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        if not self.created:
            # the person already held the role, nothing was created
            response.status_code = status.HTTP_200_OK
        return response

    def perform_create(self, serializer):
        serializer.save(project=self.project)
        self.created = serializer.created

    @extend_schema(responses=ProjectParticipantSerializer(many=True))
    def get(self, request, *args, **kwargs):
        participants = {}

        for membership in self.project.projectmember_set.select_related("member"):
            participants[membership.member] = {
                "user": membership.member,
                "roles": ["COLLABORATOR"],
                "is_owner": membership.is_owner,
            }

        switchtendings = self.project.switchtender_sites.on_site().select_related(
            "switchtender"
        )
        for switchtending in switchtendings:
            participant = participants.setdefault(
                switchtending.switchtender,
                {"user": switchtending.switchtender, "roles": [], "is_owner": False},
            )
            participant["roles"].append("SWITCHTENDER")

        participants = sorted(
            participants.values(),
            key=lambda p: (not p["is_owner"], p["user"].username),
        )

        serializer = self.get_serializer(participants, many=True)
        return Response(serializer.data)


class ProjectParticipantDetailMixin(ProjectParticipantsMixin):
    """Give the participant of the url, along with the roles they hold"""

    def get_participant(self) -> tuple[User, list[str]]:
        user = get_object_or_404(User, username=self.kwargs["email"].lower())

        roles = get_roles(user, self.project, self.request.site)
        if not roles:
            raise Http404

        return user, roles

    def is_owner(self, user) -> bool:
        return self.project.projectmember_set.filter(
            member=user, is_owner=True
        ).exists()


class ProjectParticipantDetail(ProjectParticipantDetailMixin, APIView):
    """Remove a participant from a project, whatever their roles

    The participant is given by email, in the url. Their notifications about the
    project are deleted too.

    A `404` is answered if the person is not a participant of the project, and a
    `400` if they are the owner of the project, who cannot be removed.

    The project has to be one of the current site, and the caller needs the
    `sites.manage_project_participants` permission on that site, and must
    authenticate with a service API key: only bots may manage the participants of
    a project.
    """

    @extend_schema(responses={204: None})
    def delete(self, request, *args, **kwargs):
        user, _ = self.get_participant()

        if self.is_owner(user):
            raise ValidationError(
                {"email": "The owner of a project cannot be removed."}
            )

        remove_participant(user, self.project, request.site)

        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectParticipantRoleDetail(ProjectParticipantDetailMixin, APIView):
    """Remove one role of a participant of a project, keeping the others

    The participant is given by email, and the role by its value, in the url, with
    the same values as for attaching someone to the project. Their
    notifications about the project are deleted too.

    A `404` is answered if the person does not hold the role on the project,
    and a `400` if the role is `COLLABORATOR` and they are the owner of the
    project, who cannot stop being a collaborator.

    The project has to be one of the current site, and the caller needs the
    `sites.manage_project_participants` permission on that site, and must
    authenticate with a service API key: only bots may manage the participants of
    a project.
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "role",
                location=OpenApiParameter.PATH,
                enum=["COLLABORATOR", "SWITCHTENDER"],
            )
        ],
        responses={204: None},
    )
    def delete(self, request, *args, **kwargs):
        user, roles = self.get_participant()

        role = self.kwargs["role"]
        if role not in roles:
            raise Http404

        if role == "COLLABORATOR" and self.is_owner(user):
            raise ValidationError(
                {"role": "The owner of a project cannot stop being a collaborator."}
            )

        remove_role(user, self.project, role, request.site)

        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectOwnerDetail(ProjectParticipantsMixin, GenericAPIView):
    """Change the owner of a project

    `PUT` makes the person given by email, in the `email` field, the owner of
    the project. As for project creation, they must already have an account on
    the current site: an unknown email, or the one of an account of another
    site, of a disabled account or of a bot, is rejected with a `400`.

    The person is made a collaborator of the project if they are not one yet,
    and the former owner remains a collaborator. The project phone number is
    replaced by the one of the new owner, and the advisors and collaborators of
    the project are notified of the change. Giving the current owner is a no-op,
    nobody being notified. The answer gives back the `email`.

    The project has to be one of the current site, and the caller needs the
    `sites.manage_project_participants` permission on that site, and must
    authenticate with a service API key: only bots may manage the participants of
    a project.
    """

    serializer_class = ProjectOwnerSerializer

    def put(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(project=self.project)

        return Response(serializer.data)


########################################################################
# user project statuses
########################################################################


class UserProjectStatusDetail(APIView):
    """Retrieve or update a user project status"""

    permission_classes = [permissions.IsAuthenticated]

    def get_object(self, pk):
        try:
            return models.UserProjectStatus.objects.get(pk=pk)
        except models.UserProjectStatus.DoesNotExist as exc:
            raise Http404 from exc

    def get(self, request, pk, format=None):
        ups = self.get_object(pk)
        if ups.user != request.user:
            raise Http404
        context = {"request": request}
        serializer = UserProjectStatusSerializer(ups, context=context)
        return Response(serializer.data)

    def patch(self, request, pk, format=None):
        ups = self.get_object(pk)
        if ups.user != request.user:
            raise Http404
        context = {"request": request, "view": self, "format": format}
        serializer = UserProjectStatusSerializer(
            ups, context=context, data=request.data
        )
        if serializer.is_valid():
            old = copy(ups)
            new = serializer.save()
            if new:
                signals.project_userprojectstatus_updated.send(
                    sender=self, old_one=old, new_one=new
                )
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class UserProjectStatusList(APIView):
    """List all user project status"""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, format=None):
        ups = fetch_the_site_project_statuses_for_user(request.site, request.user)
        context = {"request": request}

        serializer = UserProjectStatusForListSerializer(ups, context=context, many=True)
        return Response(serializer.data)


def fetch_the_site_project_statuses_for_user(site, user):
    """Returns the complete user project status list for user on site

    Here we face a n+1 fetching problem that happens at multiple levels
    implying an explosition of requests (order of 400+ request for 30+ projects)
    The intent is to fetch each kind of objects in on request and then to
    reattache the information to the appropriate object.
    """
    project_statuses = models.UserProjectStatus.objects.filter(
        user=user, project__deleted=None, project__sites=site
    ).exclude(project__project_sites__status__in=["DRAFT", "REJECTED"])

    # create missing user project status
    create_missing_user_project_statuses(site, user, project_statuses)

    # fetch all projects statuses for user
    project_statuses = list(project_statuses.prefetch_related("user__profile"))

    # associate related project information with each user project status
    update_user_project_status_with_their_project(site, user, project_statuses)

    # asscoiated related notification to their projects
    update_project_statuses_with_their_notifications(site, user, project_statuses)

    return project_statuses


def create_missing_user_project_statuses(site, user, project_statuses):
    """Create user projects statuses for given projects"""

    # get projects with no user project status
    ids = list(project_statuses.values_list("project__id", flat=True))
    projects = models.Project.on_site.for_user(user).exclude(id__in=ids)

    # create the missing ones
    new_statuses = [
        models.UserProjectStatus(user=user, site=site, project=p, status="NEW")
        for p in projects
    ]
    models.UserProjectStatus.objects.bulk_create(
        new_statuses, ignore_conflicts=True
    )  # XXX Might be a better way


def update_user_project_status_with_their_project(site, user, project_statuses):
    """Fetch all related projects and associate them with their project status"""

    # fetch all requested projects and their annotations in a single query
    ids = [ps.project_id for ps in project_statuses]
    projects = {p.id: p for p in fetch_site_projects_with_ids(site, ids)}

    # fetch all related site project switchtender to annotate furthemore the project
    switchtendering = {
        ps["project_id"]: ps["is_observer"]
        for ps in models.ProjectSwitchtender.objects.filter(
            site=site, switchtender=user, project_id__in=ids
        ).values("project_id", "is_observer")
    }

    # update project statuses with the right project and switchtendering statuses
    for ps in project_statuses:
        ps.project = projects[ps.project_id]
        ps.is_switchtender = ps.project_id in switchtendering
        ps.is_observer = switchtendering.get(ps.project_id, False)


def update_project_statuses_with_their_notifications(site, user, project_statuses):
    """Fetch all the related notifications and associate them w/ their projects"""

    # projects of interest
    project_ids = [s.project_id for s in project_statuses]

    notifications = notifications_models.Notification.on_site.filter(recipient=user)

    project_ct = ContentType.objects.get_for_model(models.Project)

    advisor_group = get_group_for_site("advisor", site)
    advisors = [
        int(advisor) for advisor in advisor_group.user_set.values_list("id", flat=True)
    ]

    unread_notifications = (
        notifications.filter(
            target_content_type=project_ct.pk, target_object_id__in=project_ids
        )
        .unread()
        .order_by("target_object_id")
    )

    # fetch the related notifications
    all_unread_notifications = (
        unread_notifications.values(project_id=F("target_object_id"))
        .annotate(count=Count("id", distinct=True))
        .annotate(
            unread_public_messages=Count(
                "id", filter=Q(verb=verbs.Conversation.POST_MESSAGE)
            )
        )
        .annotate(
            unread_private_messages=Count(
                "id", filter=Q(verb=verbs.Conversation.PRIVATE_MESSAGE)
            )
        )
        .annotate(
            new_recommendations=Count("id", filter=Q(verb=verbs.Recommendation.CREATED))
        )
    )
    notifications = {n["project_id"]: n for n in all_unread_notifications}

    # Specific request for collaborator activity as it relies on exclusion
    collaborator_activity = (
        unread_notifications.exclude(actor_object_id__in=advisors)
        .values(project_id=F("target_object_id"))
        .annotate(activity=Count("id"))
    )
    collaborators = {n["project_id"]: n["activity"] for n in collaborator_activity}

    # the empty dict is going to be used read only, so sharing same object
    empty = {
        "count": 0,
        "has_collaborator_activity": False,
        "unread_public_messages": 0,
        "unread_private_messages": 0,
        "new_recommendations": 0,
    }

    # for each project associate the corresponding notifications
    for ps in project_statuses:
        ps.project.notifications = notifications.get(str(ps.project_id), empty)
        active = bool(collaborators.get(str(ps.project_id)))
        ps.project.notifications["has_collaborator_activity"] = active


def fetch_site_projects_with_ids(site, ids):
    """Return site projects with given ids including annotations."""
    return (
        models.Project.objects.filter(id__in=ids)
        .prefetch_related("commune__department")
        .prefetch_related("switchtenders__profile")
        .prefetch_related("project_sites")
        .prefetch_related("switchtenders__profile__organization")
        .annotate(
            recommendation_count=Count(
                "tasks",
                filter=Q(tasks__public=True, tasks__site=site),
                distinct=True,
            )
        )
        .annotate(
            public_message_count=Count(
                "notes",
                filter=Q(notes__public=True, notes__site=site),
                distinct=True,
            )
        )
        .annotate(
            private_message_count=Count(
                "notes",
                filter=Q(notes__public=False, notes__site=site),
                distinct=True,
            )
        )
    )


########################################################################
# Topic API
########################################################################


class TopicViewSet(viewsets.ReadOnlyModelViewSet):
    """API endpoint that allows searching for topics"""

    serializer_class = TopicSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = LargeResultsSetPagination
    search_fields = ["name"]
    filter_backends = [VectorSearchFilter]
    search_min_rank = 0.05

    def get_queryset(self):
        """Return a list of all topics."""
        restrict_to = self.request.query_params.get("restrict_to", None)
        topics = models.Topic.objects.none()
        if restrict_to:
            # Warning : make sure the models mapping here have a "deleted" field or change the code below ;)
            # If not, a django.core.exceptions.FieldError will be throw.
            models_mapping = {
                "projects": "projects",
                "recommendations": "tasks",
            }
            try:
                topics = (
                    models.Topic.objects.filter(
                        **{f"{models_mapping[restrict_to]}__deleted": None}
                    )
                    .annotate(ntag=Count(models_mapping[restrict_to]))
                    .exclude(ntag=0)
                )
            except KeyError:
                pass

        return topics


########################################################################
# Project Site API (status on given site)
########################################################################

# /project/:X/moderate (POST)
# /projects/status (GET => list)
# /projects/status/:X (PATCH => "status")


class IsProjectLister(permissions.BasePermission):
    """Advisors and staff of the site, who may list its projects"""

    def has_permission(self, request, view):
        return has_perm(request.user, "sites.list_projects", request.site)


class ProjectSiteViewSet(viewsets.GenericViewSet):
    """
    API endpoint for listing project state relative to a site
    """

    serializer_class = ProjectSiteSerializer
    permission_classes = [permissions.IsAuthenticated, IsProjectLister]

    def get_queryset(self):
        qs = models.ProjectSite.objects.filter(site=self.request.site)

        if not has_perm(self.request.user, "list_projects", self.request.site):
            # from PROJECTSITE_STATES
            qs = qs.exclude(status="TO_PROCESS")
        if not has_perm(self.request.user, "moderate_projects", self.request.site):
            qs = qs.exclude(status__in=["DRAFT", "PRE_DRAFT"])
        return qs

    def list(self, request):
        serializer = self.get_serializer_class()
        data = serializer(self.get_queryset(), many=True).data

        return Response(data, status=status.HTTP_200_OK)

    def partial_update(self, request, pk=None):
        project_site = get_object_or_404(
            self.get_queryset(),
            pk=pk,
        )

        serializer = ProjectSiteSerializer(
            project_site, data=request.data, partial=True
        )
        if serializer.is_valid():
            serializer.save()
            return Response(status=status.HTTP_204_NO_CONTENT)

        return Response(status=status.HTTP_400_BAD_REQUEST)


########################################################################
# Document API
########################################################################


class DocumentViewSet(
    mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    """API endpoint that allows manipulating Documents"""

    permission_classes = [permissions.IsAuthenticated, BaseConversationPermission]
    queryset = models.Document.objects
    parsers = (
        JSONParser,
        MultiPartParser,
        FormParser,
    )

    def get_queryset(self):
        project_id = int(self.kwargs["project_id"])
        return self.queryset.filter(project_id=project_id)

    def get_serializer_class(self):
        if self.action == "create":
            return NewDocumentSerializer
        return DocumentSerializer

    def perform_create(self, serializer):
        instance = serializer.save(
            project_id=int(self.kwargs["project_id"]),
            uploaded_by=self.request.user,
            site=get_current_site(self.request),
        )
        signals.document_uploaded.send(sender=self.create, instance=instance)


# eof
