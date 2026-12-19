#!/usr/bin/env python


from actstream.models import Action
from django.contrib.auth.models import User
from django.db.models import Count, Q
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from recoco import verbs
from recoco.apps.plugins.manager import get_site_plugin_manager
from recoco.apps.projects import models as projects_models

from . import signals
from .models import Message, exclude_plugin_only_messages
from .permissions import CanViewConversation, MessagePermission
from .serializers import ActivitySerializer, MessageSerializer, ParticipantSerializer


@extend_schema(
    parameters=[
        OpenApiParameter("project_id", OpenApiTypes.INT, OpenApiParameter.PATH),
        OpenApiParameter("id", OpenApiTypes.INT, OpenApiParameter.PATH),
    ]
)
class MessageViewSet(viewsets.ModelViewSet):
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated, MessagePermission]
    queryset = Message.objects.none()

    def get_queryset(self):
        project_id = int(self.kwargs["project_id"])
        return exclude_plugin_only_messages(
            Message.objects.filter(project_id=project_id)
        ).annotate(
            unread=Count(
                "notifications",
                filter=Q(
                    notifications__unread=True,
                    notifications__recipient=self.request.user,
                ),
            )
        )

    def perform_destroy(self, instance):
        instance.soft_delete()

    def perform_create(self, serializer):
        instance = serializer.save(
            posted_by=self.request.user, project_id=self.kwargs["project_id"]
        )
        signals.message_posted.send(sender=self.perform_create, message=instance)

    def perform_update(self, serializer):
        instance = serializer.save()
        signals.message_updated.send(sender=self.perform_update, message=instance)

    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def mark_as_read(self, request, project_id, pk):
        """
        Mark user's notifications as read for a given message.
        We do not need more than IsAuthenticated to ensure no side effects.
        XXX This exposes potential Message IDs from an unhautorized account (not critical)
        """

        is_hijacked = getattr(request.user, "is_hijacked", False)

        if not is_hijacked:
            message = self.get_object()

            message.notifications.unread().filter(
                public=True,
            ).mark_all_as_read(self.request.user)

        return Response(status=status.HTTP_202_ACCEPTED)


@extend_schema(
    parameters=[OpenApiParameter("project_id", OpenApiTypes.INT, OpenApiParameter.PATH)]
)
class ActivityViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """
    Permissions:
     - list/read, one/read for anyone having "projects.view_public_notes"
    """

    serializer_class = ActivitySerializer
    permission_classes = [CanViewConversation]
    queryset = Action.objects.none()

    activity_verbs = [
        verbs.Recommendation.IN_PROGRESS,
        verbs.Recommendation.NOT_APPLICABLE,
        verbs.Recommendation.DONE,
    ]

    def get_queryset(self):
        project_id = int(self.kwargs["project_id"])
        project = projects_models.Project.objects.get(id=project_id)

        activity_verbs = list(self.activity_verbs)
        for plugin_verbs in get_site_plugin_manager(
            self.request
        ).hook.conversation_activity_verbs():
            activity_verbs.extend(plugin_verbs)

        return project.target_actions.filter(verb__in=activity_verbs, public=True)


@extend_schema(
    parameters=[OpenApiParameter("project_id", OpenApiTypes.INT, OpenApiParameter.PATH)]
)
class ParticipantViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """
    Permissions:
     - list/read, one/read for anyone having "projects.view_public_notes"
    """

    queryset = User.objects
    serializer_class = ParticipantSerializer
    permission_classes = [CanViewConversation]

    def get_queryset(self):
        project_id = int(self.kwargs["project_id"])

        return (
            self.queryset.prefetch_related("project_messages")
            .select_related("profile")
            .filter(project_messages__project_id=project_id)
            .distinct()
        )
