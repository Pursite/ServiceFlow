from urllib.parse import unquote, urlsplit

from apps.tenants.showcase import card, showcase_rows
from django.conf import settings
from django.db import OperationalError
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.template import TemplateDoesNotExist
from django.template.loader import get_template
from django.templatetags.static import static
from django.utils import translation
from django.utils.cache import patch_vary_headers
from django.utils.html import escape
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from .localization import cookie_locale, is_api, request_locale, supported_locale

ERROR_PAGES = {
    "bad_request": (_("Bad request"), _("Check the request and try again.")),
    "forbidden": (_("Access denied"), _("You do not have access to this page.")),
    "csrf_failed": (_("Request could not be verified"), _("Refresh the page and try again.")),
    "not_found": (_("Page not found"), _("The page may have moved or may be unavailable.")),
    "server_error": (_("Something went wrong"), _("Please try again in a moment.")),
}


def render_page(request, template, *, status=200, language=None, **context):
    language = language or request_locale(request)
    with translation.override(language):
        html = get_template(template).render(
            {
                "language": language,
                "direction": "rtl" if language == "fa" else "ltr",
                "language_next": request.get_full_path(),
                "csrf_token": get_token(request),
                **context,
            }
        )
    response = HttpResponse(html, status=status, headers={"Content-Language": language})
    patch_vary_headers(response, ("Cookie",))
    return response


@require_safe
def landing(request):
    response = HttpResponseRedirect(
        "/en/" if cookie_locale(request) == "en" else "/fa/", status=302
    )
    response["Cache-Control"] = "no-store"
    return response


@require_safe
@never_cache
def development_spa(request, **kwargs):
    """Hand links from the direct development preview to the standard Vite origin."""
    host, _, port = request.get_host().partition(":")
    if settings.PRODUCTION or settings.TESTING or host not in {"localhost", "127.0.0.1"}:
        return error_response(request, 404, "not_found")
    if port == "5173":
        return error_response(request, 404, "not_found")
    return HttpResponseRedirect(f"http://{host}:5173{request.get_full_path()}")


@require_safe
@never_cache
def localized_landing(request, language):
    unavailable = False
    try:
        businesses = [card(row, language) for row in showcase_rows()[:6]]
    except OperationalError:
        businesses = []
        unavailable = True
    origin = settings.PUBLIC_SITE_ORIGIN
    response = render_page(
        request,
        "landing.html",
        status=503 if unavailable else 200,
        language=language,
        page_title=_("Discover personal services near you"),
        page_description=_(
            "Explore barbershops, beauty salons and wellness studios in Iran. "
            "Get to know businesses, their teams and the services they offer."
        ),
        businesses=businesses,
        unavailable=unavailable,
        indexable=settings.PUBLIC_INDEXING_ENABLED and not unavailable,
        origin=origin,
        social_image=origin + static("serviceflow/landing/v2/hero-social.webp") if origin else "",
    )
    if cookie_locale(request) != language:
        set_locale_cookie(request, response, language)
    return response


@require_safe
def robots(request):
    if not settings.PUBLIC_INDEXING_ENABLED:
        return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")
    return HttpResponse(
        f"User-agent: *\nAllow: /\nSitemap: {settings.PUBLIC_SITE_ORIGIN}/sitemap.xml\n",
        content_type="text/plain",
    )


@require_safe
def sitemap(request):
    if not settings.PUBLIC_INDEXING_ENABLED:
        return error_response(request, 404, "not_found")
    origin = escape(settings.PUBLIC_SITE_ORIGIN)
    return HttpResponse(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url><loc>{origin}/fa/</loc></url><url><loc>{origin}/en/</loc></url></urlset>",
        content_type="application/xml",
    )


def local_destination(value):
    if not value or len(value) > 2048:
        return "/"
    path = unquote(value)
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
        or not url_has_allowed_host_and_scheme(value, allowed_hosts=set())
    ):
        return "/"
    return value if urlsplit(value).path.startswith("/") else "/"


@require_POST
@csrf_protect
def set_language(request):
    selected = supported_locale(request.POST.get("language"))
    if not selected or len(request.POST.getlist("language")) != 1:
        return error_response(request, 400, "bad_request")
    response = HttpResponseRedirect(local_destination(request.POST.get("next")), status=303)
    set_locale_cookie(request, response, selected)
    response["Cache-Control"] = "no-store"
    return response


def set_locale_cookie(request, response, selected):
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        selected,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        secure=request.is_secure(),
        samesite=settings.LANGUAGE_COOKIE_SAMESITE,
    )


def error_response(request, status, code):
    language = request_locale(request)
    title, message = ERROR_PAGES[code]
    with translation.override(language):
        if is_api(request):
            from apps.common.api_messages import error_body

            response = JsonResponse(error_body(code), status=status)
        else:
            try:
                response = render_page(
                    request, "error.html", status=status, title=title, message=message
                )
            except TemplateDoesNotExist:
                response = HttpResponse(
                    str(message), status=status, content_type="text/plain; charset=utf-8"
                )
    response["Cache-Control"] = "no-store"
    response["Content-Language"] = language
    patch_vary_headers(response, ("Cookie", "Accept-Language") if is_api(request) else ("Cookie",))
    return response


def bad_request(request, exception):
    return error_response(request, 400, "bad_request")


def permission_denied(request, exception):
    return error_response(request, 403, "forbidden")


def not_found(request, exception):
    return error_response(request, 404, "not_found")


def server_error(request):
    return error_response(request, 500, "server_error")


def csrf_failure(request, reason=""):
    return error_response(request, 403, "csrf_failed")
