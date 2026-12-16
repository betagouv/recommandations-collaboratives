from django.contrib.sites.shortcuts import get_current_site
from django.db.models import Prefetch
from rest_framework.filters import BaseFilterBackend
from rest_framework.permissions import SAFE_METHODS, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from recoco.apps.geomatics.models import AdministrativeUnit1
from recoco.rest_api.filters import StrictWordTrigramSimilaritySearchFilter
from recoco.rest_api.pagination import StandardResultsSetPagination
from recoco.utils import has_perm

from . import serializers
from .models import Contact, Organization, OrganizationGroup


class AddressbookPermissionOrRetrieveOnly(IsAuthenticated):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False

        if request.method in SAFE_METHODS:
            if view.action == "retrieve":  # everyone should be able to read a contact
                return True

            return has_perm(request.user, "sites.use_addressbook", request.site)

        return has_perm(request.user, "sites.change_addressbook", request.site)


class OrganizationGroupViewSet(ModelViewSet):
    serializer_class = serializers.OrganizationGroupSerializer
    queryset = OrganizationGroup.objects.all()
    permission_classes = [AddressbookPermissionOrRetrieveOnly]
    pagination_class = StandardResultsSetPagination

    filter_backends = [StrictWordTrigramSimilaritySearchFilter]

    trgm_search_fields = ["name"]
    trgm_search_min_rank = 0.3


class OrganizationViewSet(ModelViewSet):
    permission_classes = [AddressbookPermissionOrRetrieveOnly]
    pagination_class = StandardResultsSetPagination
    filter_backends = [StrictWordTrigramSimilaritySearchFilter]

    trgm_search_fields = [("name", 1.5), "group__name"]
    trgm_search_min_rank = 0.3

    search_fields = ["name"]
    search_min_rank = 0.05

    def get_queryset(self):
        queryset = Organization.on_site.all()
        if self.action not in ("list", "retrieve"):
            return queryset
        return queryset.prefetch_related(
            Prefetch(
                "admin_units_1",
                AdministrativeUnit1.on_site.select_related("admin_unit_0"),
            )
        )

    def get_serializer_class(self):
        match self.action:
            case "list":
                return serializers.OrganizationListSerializer
            case "retrieve":
                return serializers.OrganizationDetailSerializer
            case "partial_update":
                return serializers.OrganizationWritableSerializer
            case "update":
                return serializers.OrganizationWritableSerializer
            case "create":
                return serializers.OrganizationWritableSerializer
            case _:
                return serializers.OrganizationSerializer

    def create(self, request, *args, **kwargs):
        instance = Organization.objects.filter(name=request.data["name"]).first()
        if instance is not None:
            # if someone create an organization that exists in another site we just enable this one to the new one
            instance.sites.add(get_current_site(request))
            serializer = self.get_serializer(instance)
            # todo handle potential new data from creation request. Now it is discarded
            return Response(serializer.data)
        return super().create(request, *args, **kwargs)


class OrgaStartswithFilterBackend(BaseFilterBackend):
    def filter_queryset(self, request, queryset, view):
        orga_sw = request.query_params.get("orga-startswith")
        if not orga_sw:
            return queryset
        return queryset.filter(organization__name__istartswith=orga_sw).order_by(
            "organization__name", "last_name", "first_name"
        )


class AdministrativeUnit1FilterBackend(BaseFilterBackend):
    def filter_queryset(self, request, queryset, view):
        admin_units_1 = request.query_params.getlist("admin_units_1")
        if not admin_units_1:
            return queryset
        units = AdministrativeUnit1.on_site.filter(code__in=admin_units_1)
        return queryset.filter(organization__admin_units_1__in=units)


class ContactViewSet(ModelViewSet):
    filter_backends = [
        OrgaStartswithFilterBackend,
        AdministrativeUnit1FilterBackend,
        StrictWordTrigramSimilaritySearchFilter,
    ]
    permission_classes = [AddressbookPermissionOrRetrieveOnly]
    pagination_class = StandardResultsSetPagination

    trgm_search_fields = [
        ("last_name", 1.25),
        "first_name",
        ("division", 1.25),
        ("organization__name", 1.5),
        "organization__group__name",
    ]
    trgm_search_min_rank = 0.37

    def get_queryset(self):
        return Contact.on_site.select_related("organization__group")

    def filter_queryset(self, queryset):
        return super().filter_queryset(queryset).distinct()

    def get_serializer_class(self):
        match self.action:
            case "list":
                return serializers.ContactListSerializer
            case "retrieve":
                return serializers.ContactDetailSerializer
            case _:
                return serializers.ContactSerializer
