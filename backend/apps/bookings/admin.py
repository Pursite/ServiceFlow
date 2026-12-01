from uuid import UUID, uuid4

from django.contrib import admin
from django.db import DatabaseError
from django.http import Http404, JsonResponse
from django.urls import path
from django.utils.translation import get_language
from django.views.decorators.http import require_POST

from apps.common.api_messages import error_body
from apps.tenants.services import TenantError

from . import services
from .models import Booking


@admin.register(Booking)
class BookingRecoveryAdmin(admin.ModelAdmin):
    """Expose the recovery command without the default booking or history screens."""

    def get_model_perms(self, request):
        return {}

    def has_view_permission(self, request, obj=None):
        return False

    has_add_permission = has_change_permission = has_delete_permission = has_view_permission

    def get_urls(self):
        return [
            path(
                "<uuid:booking_id>/resolve-provider/",
                self.admin_site.admin_view(require_POST(self.recover)),
                name="bookings_recover_provider",
            ),
        ]

    def recover(self, request, booking_id):
        if not request.user.has_perm("bookings.recover_provider_booking"):
            raise Http404
        try:
            revision = int(request.POST["revision"])
            key = UUID(request.POST["idempotency_key"])
            if not 1 <= revision < 2**63:
                raise ValueError
        except KeyError, ValueError:
            return JsonResponse(error_body("validation_error"), status=400)
        request.correlation_id = uuid4()
        try:
            booking, _, _ = services.retry_command(
                lambda: services.change_booking(
                    request,
                    booking_id,
                    "recover",
                    {},
                    revision,
                    key,
                    platform=True,
                    locale="fa" if get_language() == "fa" else "en",
                )
            )
        except TenantError as error:
            return JsonResponse(error_body(error.code), status=error.status)
        except DatabaseError:
            return JsonResponse(error_body("booking_check_unavailable"), status=503)
        return JsonResponse(
            {"id": booking.pk, "state": booking.state, "revision": str(booking.revision)}
        )
