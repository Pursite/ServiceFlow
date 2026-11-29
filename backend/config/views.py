from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.template import TemplateDoesNotExist
from django.template.loader import get_template
from django.utils import translation
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from .localization import is_api, request_locale, supported_locale

ERROR_PAGES = {
    "bad_request": (_("Bad request"), _("Check the request and try again.")),
    "forbidden": (_("Access denied"), _("You do not have access to this page.")),
    "csrf_failed": (_("Request could not be verified"), _("Refresh the page and try again.")),
    "not_found": (_("Page not found"), _("The page may have moved or may be unavailable.")),
    "server_error": (_("Something went wrong"), _("Please try again in a moment.")),
}


def render_page(request, template, *, status=200, **context):
    language = request_locale(request)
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
    return render_page(request, "landing.html")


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
    response.set_cookie(
        settings.LANGUAGE_COOKIE_NAME,
        selected,
        max_age=settings.LANGUAGE_COOKIE_AGE,
        secure=request.is_secure(),
        samesite=settings.LANGUAGE_COOKIE_SAMESITE,
    )
    response["Cache-Control"] = "no-store"
    return response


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
