from datetime import timedelta

import sentry_sdk
from cookie_consent.util import get_cookie_value_from_request
from django.conf import settings
from django.contrib.auth import login
from django.contrib.sites.models import Site
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.http import urlencode
from sesame.middleware import AuthenticationMiddleware as SesameAuthenticationMiddleware
from sesame.utils import get_user
from waffle.templatetags import waffle_tags

from recoco.apps.home.adapters import confirm_email
from recoco.apps.home.models import SiteConfiguration, UserProfile
from recoco.apps.social_account.views import SILENT_LOGIN_WAS_TRIED_SESSION_KEY


class CurrentSiteConfigurationMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        if not hasattr(request, "site"):
            raise ImproperlyConfigured(
                "The request object does not have a 'site' attribute. "
                "Ensure that the site middleware is applied before this middleware."
            )

        # TODO: use SiteConfiguration.objects.get() instead of filter().first()
        # Because the site configuration should be unique per site and always exist.
        request.site_config = (
            SiteConfiguration.objects.filter(site=request.site)
            .prefetch_related("onboarding_questions", "crm_available_tags")
            .select_related("project_survey")
            .first()
        )

        return self.get_response(request)


class EmbedMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        if (
            request.headers.get("Sec-Fetch-Dest") == "iframe"
            or request.GET.get("embed") == "1"
        ) and waffle_tags.flag_is_active(request, "embeddable"):
            request.session["is_embedded"] = True
        request.is_embedded = request.session.get("is_embedded", False)

        response = self.get_response(request)

        if request.is_embedded:
            # A SameSite=Lax cookie is dropped inside a cross-site iframe, so
            # the banner would come back on every load. Follow the session
            # cookie: is_embedded lives in the session, so if that one cannot
            # cross sites here, relaxing this one buys nothing anyway.
            morsel = response.cookies.get(settings.COOKIE_CONSENT_NAME)
            if morsel is not None and settings.SESSION_COOKIE_SECURE:
                morsel["samesite"] = "None"
                morsel["secure"] = True

        site_config = getattr(request, "site_config", None)
        if request.is_embedded and site_config is not None:
            allowed_origins = site_config.embed_allowed_origins
            if allowed_origins:
                # frame-ancestors is the modern, multi-origin-capable
                # replacement for X-Frame-Options: ALLOW-FROM (unsupported
                # by browsers). Only the origins configured for this site
                # (Django admin only) may embed it; everyone else falls
                # back to the default SAMEORIGIN behaviour.
                response.xframe_options_exempt = True
                # _csp_update is used to update django-csp config
                old_csp_update = (
                    response._csp_update if hasattr(response, "_csp_update") else {}
                )
                old_frame_ancestors = (
                    old_csp_update.pop("frame-ancestors")
                    if "frame-ancestors" in old_csp_update
                    else []
                )
                response._csp_update = {
                    **old_csp_update,
                    "frame-ancestors": [*old_frame_ancestors, *allowed_origins],
                }

        return response


class ProConnectSilentLoginMiddleware:
    """
    On the login page, try once per session to log the user in through
    ProConnect without interaction (prompt=none). Not used when embedded:
    ProConnect cannot run inside an iframe, supporting it requires a
    dedicated development.
    """

    # right now only runs on the login page so it could be a custom view instead of a middleware
    # todo check if we want this to run on other pages too

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        if self._should_try_silent_login(request):
            params = {}
            if next_url := request.GET.get("next"):
                params["next"] = next_url
            url = reverse(
                "openid_connect_silent_login", kwargs={"provider_id": "proconnect"}
            )
            if params:
                url += "?" + urlencode(params)
            return HttpResponseRedirect(url)

        return self.get_response(request)

    def _should_try_silent_login(self, request: HttpRequest) -> bool:
        if request.method != "GET" or request.user.is_authenticated:
            return False
        if getattr(request, "is_embedded", False):
            return False
        if request.session.get(SILENT_LOGIN_WAS_TRIED_SESSION_KEY):
            return False
        try:
            if resolve(request.path_info).url_name != "account_login":
                return False
        except Resolver404:
            return False
        return waffle_tags.flag_is_active(request, "proconnect_login")


class PreviousActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        now = timezone.now()
        if (
            request.user.is_authenticated
            and not request.user.is_hijacked
            and (
                request.user.profile.previous_activity_at is None
                or request.user.profile.previous_activity_at < now + timedelta(days=1)
            )
        ):
            try:
                # update() rather than save() so that signals are not sent
                UserProfile.objects.filter(user_id=request.user.pk).update(
                    previous_activity_at=now,
                    previous_activity_site=request.site,
                )
            except Exception as e:
                sentry_sdk.capture_exception(e)

        return self.get_response(request)


class SetEnableSesameCookieMiddleware:
    """
    Middleware to set user cookie
    If user is authenticated and there is no cookie, set the cookie,
    If the user is not authenticated and the cookie remains, delete it
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        response = self.get_response(request)
        # if user, cookie consent but no cookie, set cookie
        if (
            request.user.is_authenticated
            and not getattr(request.user, "is_hijacked", True)
            # during hijacking request.user is the hijacked one and is_hijacked is not set
            and get_cookie_value_from_request(request, "preferences", "enable-sesame:")
            and request.COOKIES.get("enable-sesame-user-id", None) != request.user.id
        ):
            current_site = Site.objects.get_current()
            domain = current_site.domain
            response.set_cookie(
                "enable-sesame-user-id",
                request.user.id,
                max_age=timedelta(weeks=52 * 2),  # two years
                domain=domain,
                httponly=True,
                secure=True,
            )
        return response


class SesameWithCookieMiddleware(SesameAuthenticationMiddleware):
    # this code is mainly a copy of sesame's code
    # the difference is meant to check if a cookie exists before actually logging the user in
    def process_request(self, request):
        user = get_user(
            request,
            update_last_login=False if hasattr(request, "session") else None,
        )

        if user is None:
            return None
        if request.user.is_authenticated and request.user.id != user.id:
            return None

        # this cookie is meant to know if user had already signed in
        # on this device, to secure this type of authentication
        cookie_user_id = (
            request.COOKIES.get("enable-sesame-user-id", None)
            if get_cookie_value_from_request(request, "preferences", "enable-sesame:")
            else None
        )
        if cookie_user_id is None:
            return None

        if int(cookie_user_id) != user.id:
            # we don't change the authenticated user. If the previous one does not have access,
            # we rely that the 403 page reminds the user of the authentication status
            return None

        confirm_email(request, user)  # login by email means that email is accessible
        login(request, user)
        # specific tests below comes from sesame original code
        if (
            hasattr(request, "user")
            and request.method == "GET"
            and not self.is_safari(request)
        ):
            return self.get_redirect(request)
