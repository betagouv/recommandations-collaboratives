from django.conf import settings
from django.http import HttpRequest

from recoco import __version__
from recoco.apps.geomatics.models import GeographicConfiguration


def embed(request: HttpRequest) -> dict:
    return {"is_embedded": getattr(request, "is_embedded", False)}


def sentry_frontend(request: HttpRequest) -> dict:
    if settings.DEBUG:
        return {}

    config = {
        "dsn": settings.SENTRY_FRONTEND_DSN,
        "release": f"recoco@{__version__}",
    }
    if request.user.is_authenticated:
        config["userId"] = request.user.id
    return {"sentry_frontend_config": config}


def country_config(request: HttpRequest) -> dict:
    site_config = getattr(request, "site_config", None)
    if site_config is None:
        return {"country_config": None}
    return {
        "country_config": GeographicConfiguration.get_cached(
            site_config.geographic_configuration_id
        )
    }
