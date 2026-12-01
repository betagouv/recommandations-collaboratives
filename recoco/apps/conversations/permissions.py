from rest_framework.permissions import SAFE_METHODS, BasePermission

from recoco.apps.projects import models as projects_models
from recoco.utils import has_perm

from .models import Message


class BaseConversationPermission(BasePermission):
    def has_permission(self, request, view):
        project = projects_models.Project.objects.get(pk=view.kwargs["project_id"])
        if request.method in SAFE_METHODS:
            return has_perm(request.user, "projects.view_public_notes", project)
        return has_perm(request.user, "projects.use_public_notes", project)


class MessagePermission(BaseConversationPermission):
    def has_object_permission(self, request, view, obj: Message):
        return request.method in SAFE_METHODS or obj.posted_by == request.user


class CanViewConversation(BasePermission):
    def has_permission(self, request, view):
        project = projects_models.Project.objects.get(pk=view.kwargs["project_id"])
        return has_perm(request.user, "projects.view_public_notes", project)
