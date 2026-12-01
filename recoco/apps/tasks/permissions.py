from rest_framework.generics import get_object_or_404
from rest_framework.permissions import BasePermission

from recoco.apps.projects import models as projects_models
from recoco.utils import has_perm


class CanManageTasks(BasePermission):
    def has_permission(self, request, view):
        project = get_object_or_404(
            projects_models.Project, sites=request.site, pk=view.kwargs["project_id"]
        )
        return has_perm(request.user, "projects.manage_tasks", project)
