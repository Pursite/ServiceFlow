"""Resolve the application language independently of session and user state."""

from django.conf import settings
from django.utils import translation
from django.utils.cache import patch_vary_headers

LANGUAGES = ("fa", "en")


def supported_locale(value):
    return value if value in LANGUAGES else None


def is_api(request):
    return request.path_info == "/api/v1" or request.path_info.startswith("/api/v1/")


def cookie_locale(request):
    return supported_locale(request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME))


def request_locale(request):
    preference = cookie_locale(request)
    if is_api(request):
        return supported_locale(request.headers.get("Accept-Language")) or preference or "en"
    return preference or settings.LANGUAGE_CODE


def reference_locale(request, explicit=None, default=None):
    """Preserve an endpoint's legacy projection in the absence of a preference."""
    return explicit if explicit is not None else cookie_locale(request) or default


class ApplicationLocaleMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.LANGUAGE_CODE = request_locale(request)
        with translation.override(request.LANGUAGE_CODE):
            response = self.get_response(request)
        response.headers.setdefault("Content-Language", request.LANGUAGE_CODE)
        patch_vary_headers(
            response, ("Cookie", "Accept-Language") if is_api(request) else ("Cookie",)
        )
        return response
