# encoding: utf-8

from django.contrib.sites import models as sites_models
from django.http import Http404
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema
from notifications import models as notifications_models
from notifications import views as notifications_views
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import api_view
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from recoco.apps.api_keys.authentication import WITH_SERVICE_API_KEY
from recoco.apps.api_keys.permissions import IsServiceAPIKey

from .permissions import CanManageUsers
from .serializers import SiteSerializer, UserCreationSerializer


class MarkedAsReadResponseSerializer(serializers.Serializer):
    marked_as_read = serializers.IntegerField()


class UserNotificationsMarkOneAsRead(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Mark one notification of the current user as read",
        request=None,
        responses={200: MarkedAsReadResponseSerializer},
    )
    def patch(self, request, pk):
        try:
            notification = request.user.notifications.get(pk=pk)
        except notifications_models.Notification.DoesNotExist as exc:
            raise Http404 from exc

        count = 0
        is_hijacked = getattr(request.user, "is_hijacked", False)

        if not is_hijacked:
            if notification.unread:
                count = 1
                notification.mark_as_read()

        return Response({"marked_as_read": count}, status=status.HTTP_200_OK)


class UserNotificationsMarkAllAsRead(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Mark all notifications of the current user as read",
        request=None,
        responses={200: MarkedAsReadResponseSerializer},
    )
    def patch(self, request, *args, **kwargs):
        count = 0
        is_hijacked = getattr(request.user, "is_hijacked", False)

        if not is_hijacked:
            count = request.user.notifications.unread().mark_all_as_read()

        return Response({"marked_as_read": count}, status=status.HTTP_200_OK)


class UserNotificationsUnreadList(APIView):
    """Unread notifications list of the current user

    Delegates to django-notifications' `live_unread_notification_list`,
    which was previously exposed as a plain (undocumented) Django view.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="List unread notifications of the current user",
        description=(
            "Payload in django-notifications' live list format: "
            "a JSON object with `unread_list` (list of serializer "
            "notifications), `unread_count`, `mark_all_read_url` and "
            "`mark_all_unread_url`. Intended for the frontend's live "
            "unread notifications list."
        ),
        request=None,
        responses={
            200: OpenApiResponse(
                response=OpenApiTypes.OBJECT,
                description="django-notifications live unread list payload",
            )
        },
    )
    def get(self, request):
        return notifications_views.live_unread_notification_list(request)


# ----
# Site
# ----
class SiteViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """
    API endpoint for Sites
    """

    queryset = sites_models.Site.objects
    serializer_class = SiteSerializer
    permission_classes = [IsAuthenticated]


# recreate drf answer to call it ourserlves
@api_view(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def api_not_found(request):
    raise NotFound()


class UserViewSet(mixins.CreateModelMixin, viewsets.GenericViewSet):
    """Manage users on a site. Creation-only for now"""

    authentication_classes = WITH_SERVICE_API_KEY
    permission_classes = [IsServiceAPIKey, CanManageUsers]
    serializer_class = UserCreationSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        return {**context, "site": self.request.site}


# eof
