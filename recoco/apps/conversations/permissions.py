from rest_framework.generics import get_object_or_404
from rest_framework.permissions import SAFE_METHODS, BasePermission

from recoco.apps.projects import models as projects_models
from recoco.utils import has_perm

from .models import Message


class BaseConversationPermission(BasePermission):
    """
    Read with "projects.view_public_notes", write with "projects.use_public_notes".

    The view's URL must provide a `project_id` kwarg.
    """

    def has_permission(self, request, view):
        project = get_object_or_404(
            projects_models.Project.objects, pk=view.kwargs["project_id"]
        )
        if request.method in SAFE_METHODS:
            return has_perm(request.user, "projects.view_public_notes", project)
        return has_perm(request.user, "projects.use_public_notes", project)


class MessagePermission(BaseConversationPermission):
    """
    Same as BaseConversationPermission, and only the author may change a message.

    The view's URL must provide a `project_id` kwarg.
    """

    def has_object_permission(self, request, view, obj: Message):
        return request.method in SAFE_METHODS or obj.posted_by == request.user


class CanViewConversation(BasePermission):
    """
    Allow anyone having "projects.view_public_notes" on the project.

    The view's URL must provide a `project_id` kwarg.
    """

    def has_permission(self, request, view):
        project = get_object_or_404(
            projects_models.Project.objects, pk=view.kwargs["project_id"]
        )
        return has_perm(request.user, "projects.view_public_notes", project)
