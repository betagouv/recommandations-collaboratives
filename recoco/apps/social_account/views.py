from urllib.parse import urlencode

from allauth.socialaccount.internal import statekit
from allauth.socialaccount.providers.oauth2.views import (
    OAuth2CallbackView,
    OAuth2LoginView,
)
from django.http import HttpResponseRedirect
from django.urls import reverse

from .adapters import CustomOpenIDConnectOAuth2Adapter

# Session keys used by the silent login flow (prompt=none)
SILENT_LOGIN_IS_ONGOING_PROCESS_SESSION_KEY = "proconnect_silent"
SILENT_LOGIN_WAS_TRIED_SESSION_KEY = "proconnect_silent_tried"

# errors returned by an OIDC provider when prompt=none cannot be honoured
# https://openid.net/specs/openid-connect-core-1_0.html#AuthError
SILENT_LOGIN_ERRORS = {
    "login_required",
    "interaction_required",
    "consent_required",
    "account_selection_required",
}


def login(request, provider_id):
    view = OAuth2LoginView.adapter_view(
        CustomOpenIDConnectOAuth2Adapter(request, provider_id)
    )
    return view(request)


def callback(request, provider_id):
    silent = request.session.pop(SILENT_LOGIN_IS_ONGOING_PROCESS_SESSION_KEY, False)
    if silent and request.GET.get("error") in SILENT_LOGIN_ERRORS:
        return _silent_login_failed(request)

    view = OAuth2CallbackView.adapter_view(
        CustomOpenIDConnectOAuth2Adapter(request, provider_id)
    )
    return view(request)


def _provider_login_url(provider_id, next_url=None):
    params = {"process": "login", "auth_params": "prompt=none"}
    if next_url:
        params["next"] = next_url
    return (
        reverse("openid_connect_login", kwargs={"provider_id": provider_id})
        + "?"
        + urlencode(params)
    )


def silent_login(request, provider_id):
    """Try to log the user in through ProConnect without any interaction.

    ProConnect answers `error=login_required` on the callback when the user
    has no active session there, see `callback`.

    `next` is validated by allauth and kept in its state, see
    `_silent_login_failed`.
    """
    request.session[SILENT_LOGIN_WAS_TRIED_SESSION_KEY] = True
    request.session[SILENT_LOGIN_IS_ONGOING_PROCESS_SESSION_KEY] = True

    return HttpResponseRedirect(
        _provider_login_url(provider_id, next_url=request.GET.get("next"))
    )


def _silent_login_failed(request):
    state_id = request.GET.get("state")

    # reads data stashed by allauth during oauth login process
    # careful: uses internal data
    state = statekit.unstash_state(request, state_id) if state_id else None

    # allauth already validated `next` before stashing it
    next_url = state.get("next") if state else None
    url = reverse("account_login")
    if next_url:
        url += "?" + urlencode({"next": next_url})
    return HttpResponseRedirect(url)
