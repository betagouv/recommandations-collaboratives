"""Every view that accepts service API keys must refuse a key whose user has no
rights at all, except the open ones (auth check, OpenAPI schema).

Views are discovered from the URL resolver by their authentication_classes,
so a view that later accepts keys is covered without touching this file.
"""

import pytest
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from ..authentication import ServiceAPIKeyAuthentication
from ..models import ServiceAPIKey

IGNORED_METHODS = {"options", "head", "trace"}

# views that any valid key may reach, rights or not: the auth check, and the
# OpenAPI schema (open to any authenticated user, see SPECTACULAR_SETTINGS).
# An entry is either a URL name (every method open) or a (name, method) tuple
# (only that method open).
OPEN_TO_ANY_KEY = {
    "auth-check",
    "schema",
    "swagger-ui",
    "redoc",
    # project details juste hides behind a 404
    ("projects-detail", "get"),
    ("projects-detail", "patch"),
}


def _is_open(name, method):
    return name in OPEN_TO_ANY_KEY or (name, method) in OPEN_TO_ANY_KEY


def _walk(patterns, namespace="", params=()):
    for entry in patterns:
        entry_params = params + tuple(entry.pattern.regex.groupindex)
        if isinstance(entry, URLResolver):
            ns = f"{namespace}{entry.namespace}:" if entry.namespace else namespace
            yield from _walk(entry.url_patterns, ns, entry_params)
        elif isinstance(entry, URLPattern) and entry.name:
            yield entry, f"{namespace}{entry.name}", entry_params


def _methods(callback, view_class):
    actions = getattr(callback, "actions", None)  # viewsets
    if actions:
        return sorted(set(actions) - IGNORED_METHODS)
    return sorted(
        method
        for method in view_class.http_method_names
        if method not in IGNORED_METHODS and hasattr(view_class, method)
    )


def opted_in_endpoints():
    endpoints = set()
    for pattern, name, params in _walk(get_resolver().url_patterns):
        view_class = getattr(pattern.callback, "cls", None)
        auth_classes = getattr(view_class, "authentication_classes", ())
        if ServiceAPIKeyAuthentication not in auth_classes:
            continue
        if "format" in params:  # DRF's `.json` suffix duplicates of each route
            continue
        for method in _methods(pattern.callback, view_class):
            endpoints.add((name, tuple(sorted(set(params))), method))
    return sorted(endpoints)


OPTED_IN_ENDPOINTS = opted_in_endpoints()


def test_some_views_are_opted_in():
    # guard against the discovery silently finding nothing
    assert OPTED_IN_ENDPOINTS


def test_open_views_are_opted_in():
    # an exemption for a view that is no longer opted in would go unnoticed
    opted_in = {name for name, _, _ in OPTED_IN_ENDPOINTS} | {
        (name, method) for name, _, method in OPTED_IN_ENDPOINTS
    }
    assert OPEN_TO_ANY_KEY <= opted_in


@pytest.fixture
def rightless_key(current_site, service_account):
    _, key = ServiceAPIKey.objects.create_key(
        name="svc-rightless", user=service_account, site=current_site
    )
    return key


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name,params,method",
    OPTED_IN_ENDPOINTS,
    ids=[f"{method.upper()} {name}" for name, _, method in OPTED_IN_ENDPOINTS],
)
def test_rightless_key_is_refused_everywhere_but_open_views(
    api_client, rightless_key, name, params, method
):
    url = reverse(name, kwargs={param: 1 for param in params})

    response = getattr(api_client, method)(
        url, HTTP_AUTHORIZATION=f"Api-Key {rightless_key}"
    )

    assert (
        response.status_code != 403
        if _is_open(name, method)
        else response.status_code == 403
    ), f"{method.upper()} {url} -> {response.status_code}"
