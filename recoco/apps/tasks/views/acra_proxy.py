# encoding: utf-8

import logging

import requests
import sentry_sdk
from django.conf import settings
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    OpenApiTypes,
    extend_schema,
)
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..permissions import CanManageTasks

logger = logging.getLogger(__name__)


def _acra_headers():
    token = getattr(settings, "ACRA_API_TOKEN", None)
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _acra_url(path):
    base = settings.ACRA_API_BASE_URL.rstrip("/")
    return f"{base}{path}"


class AcraAskView(APIView):
    permission_classes = [IsAuthenticated, CanManageTasks]

    @extend_schema(
        summary="Ask ACRA to compute recommendations for the project",
        description="Proxy towards the upstream ACRA service.",
        request=OpenApiTypes.OBJECT,
        responses={
            200: OpenApiResponse(
                response=OpenApiTypes.OBJECT,
                description="ACRA ask result (pass-through payload)",
            ),
            502: OpenApiResponse(description="Upstream service unavailable."),
        },
    )
    def post(self, request, project_id):
        try:
            response = requests.post(
                _acra_url("/ask"),
                headers=_acra_headers(),
                json=request.data,
                params={"site_id": request.site.id},
                timeout=60,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.exception("ACRA /ask request failed")
            sentry_sdk.capture_exception(exc)
            return Response(
                {"detail": "Upstream service unavailable."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(response.json())


class AcraCoRecommendationsView(APIView):
    permission_classes = [IsAuthenticated, CanManageTasks]

    @extend_schema(
        summary="List the ACRA co-recommendations for the project",
        description="Proxy towards the upstream ACRA service.",
        parameters=[
            OpenApiParameter(
                name="resource_ids",
                type=OpenApiTypes.INT,
                many=True,
                required=False,
                description="Resources the co-recommendations are computed for",
            )
        ],
        responses={
            200: OpenApiResponse(
                response=OpenApiTypes.OBJECT,
                description="ACRA co-recommendations (pass-through payload)",
            ),
            502: OpenApiResponse(description="Upstream service unavailable."),
        },
    )
    def get(self, request, project_id):
        params = [
            ("resource_ids", rid)
            for rid in request.query_params.getlist("resource_ids")
        ]
        params.append(("site_id", request.site.id))

        try:
            response = requests.get(
                _acra_url("/co-recommendations"),
                headers=_acra_headers(),
                params=params,
                timeout=30,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.exception("ACRA /co-recommendations request failed")
            sentry_sdk.capture_exception(exc)
            return Response(
                {"detail": "Upstream service unavailable."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(response.json())
