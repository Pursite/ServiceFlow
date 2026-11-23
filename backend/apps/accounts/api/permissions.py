from rest_framework.permissions import BasePermission

from ..services.authentication import ASSURANCE, public_user


def full_session(request):
    return public_user(request.user) and request.session.get(ASSURANCE) == "full"


class FullSession(BasePermission):
    def has_permission(self, request, view):
        return full_session(request)


class AnonymousSession(BasePermission):
    def has_permission(self, request, view):
        return not request.user.is_authenticated
