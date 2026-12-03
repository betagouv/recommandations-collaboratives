from rest_framework import permissions

from recoco.utils import has_perm


class CanManageUsers(permissions.BasePermission):
    def has_permission(self, request, view):
        return has_perm(request.user, "sites.manage_users", request.site)
