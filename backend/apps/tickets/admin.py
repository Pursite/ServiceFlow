from uuid import UUID

from django.contrib import admin
from django.shortcuts import get_object_or_404
from django.urls import path
from django.views.decorators.http import require_safe

from apps.accounts.site_owner import is_site_owner

from . import media
from .models import Ticket
from .selectors import attachment_for


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    """Owner inspection of retained records. Conversations use the support API."""

    list_display = ("id", "category", "status", "created_at")
    list_filter = ("category", "status")
    list_per_page = 25
    list_max_show_all = 0
    ordering = ("status", "created_at", "id")
    actions = None
    search_fields = ("id",)
    show_full_result_count = False
    readonly_fields = (
        "id",
        "category",
        "description",
        "status",
        "revision",
        "created_at",
        "last_support_reply_at",
        "auto_close_at",
        "timeout_hours",
    )
    fields = readonly_fields

    def has_view_permission(self, request, obj=None):
        return is_site_owner(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_search_results(self, request, queryset, search_term):
        try:
            identifier = UUID(search_term)
        except ValueError:
            return (queryset.none() if search_term else queryset), False
        return queryset.filter(pk=identifier), False

    def get_urls(self):
        return [
            path(
                "<uuid:ticket_id>/attachment/",
                self.admin_site.admin_view(require_safe(self.attachment)),
                name="tickets_ticket_attachment",
            ),
            *super().get_urls(),
        ]

    def attachment(self, request, ticket_id):
        rows = Ticket.objects.select_related("attachment")
        get_object_or_404(rows, pk=ticket_id)
        return media.image_response(attachment_for(rows, ticket_id))
