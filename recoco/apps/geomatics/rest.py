# encoding: utf-8

"""
Views for projects application

author  : raphael.marvie@beta.gouv.fr,guillaume.libersat@beta.gouv.fr
created : 2021-05-26 15:56:20 CEST
"""

from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets

from . import models
from .serializers import (
    AdministrativeUnit0Serializer,
    AdministrativeUnit1Serializer,
    CommuneSerializer,
)


########################################################################
# REST API
########################################################################
class AdministrativeUnit1ViewSet(viewsets.ReadOnlyModelViewSet):
    def get_queryset(self):
        return (
            models.AdministrativeUnit1.objects.all()
            .select_related("admin_unit_0")
            .order_by("name")
        )

    serializer_class = AdministrativeUnit1Serializer
    # shortcut: code is unique per parent only, fine while France is the only
    # country; switch to id or a country-scoped route when adding one
    lookup_field = "code"


class AdministrativeUnit0ViewSet(viewsets.ReadOnlyModelViewSet):
    def get_queryset(self):
        return models.AdministrativeUnit0.objects.prefetch_related(
            "admin_units_1"
        ).order_by("name")

    serializer_class = AdministrativeUnit0Serializer
    # shortcut: code is unique per parent only, fine while France is the only
    # country; switch to id or a country-scoped route when adding one
    lookup_field = "code"


class CommuneViewSet(viewsets.ReadOnlyModelViewSet):
    def get_queryset(self):
        return models.Commune.objects.select_related(
            "admin_unit_1", "admin_unit_1__admin_unit_0"
        ).order_by("name")

    serializer_class = CommuneSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["postal"]


# eof
