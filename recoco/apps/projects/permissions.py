from __future__ import annotations

from rest_framework import permissions

from recoco.utils import has_perm


class CanListProjects(permissions.BasePermission):
    """Advisors and staff of the site, who may list its projects"""

    def has_permission(self, request, view):
        return has_perm(request.user, "sites.list_projects", request.site)


class CanCreateProjects(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.create_projects", request.site)


class CanManageProjectParticipants(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.manage_project_participants", request.site)


class CanDeleteProjects(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.delete_projects", request.site)


class CanChangeProjects(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.change_projects", request.site)


class CanChangeProjectLocation(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        return has_perm(request.user, "projects.change_location", obj)


class CanViewProject(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        return has_perm(request.user, "projects.view_project", obj)
