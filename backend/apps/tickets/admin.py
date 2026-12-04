from uuid import UUID

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods, require_safe

from apps.accounts.services.errors import AccountError
from apps.common.api_messages import api_message

from . import media, services
from .models import Ticket
from .selectors import attachment_for, require_support, support_tickets


class ReviewForm(forms.Form):
    revision = forms.IntegerField(min_value=1, max_value=3)
    action = forms.ChoiceField(
        choices=[("review", _("Start review")), ("close", _("Close ticket"))]
    )


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("id", "category", "status", "created_at")
    list_filter = ("category", "status")
    list_per_page = 25
    list_max_show_all = 0
    ordering = ("status", "created_at", "id")
    actions = None
    search_fields = ("id",)
    search_help_text = _("Search by exact ticket ID.")
    show_full_result_count = False

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_view_permission(self, request, obj=None):
        try:
            require_support(request.user)
        except PermissionDenied:
            return False
        return True

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        require_support(request.user)
        return super().get_queryset(request).only("category", "status", "created_at")

    def get_search_results(self, request, queryset, search_term):
        try:
            identifier = UUID(search_term)
        except ValueError:
            return (queryset.none() if search_term else queryset), False
        return queryset.filter(pk=identifier), False

    def lookup_allowed(self, lookup, value, request):
        return lookup in {"id", "category__exact", "status__exact"}

    def get_urls(self):
        return [
            path(
                "<uuid:ticket_id>/attachment/",
                self.admin_site.admin_view(self.attachment),
                name="tickets_ticket_attachment",
            ),
            *super().get_urls(),
        ]

    def history_view(self, request, object_id, extra_context=None):
        raise PermissionDenied

    @method_decorator(require_http_methods(["GET", "POST"]))
    def change_view(self, request, object_id, form_url="", extra_context=None):
        actor = request.user
        rows = support_tickets(actor)
        try:
            identifier = UUID(object_id)
        except ValueError:
            raise Http404 from None
        ticket = get_object_or_404(rows, pk=identifier)
        error = None
        if request.method == "POST":
            form = ReviewForm(request.POST)
            try:
                if not form.is_valid():
                    raise AccountError("validation_error", 400)
                services.transition(actor, ticket.pk, **form.cleaned_data)
            except AccountError as failure:
                error = failure
            else:
                self.message_user(request, _("Ticket status updated."), messages.SUCCESS)
                return redirect("admin:tickets_ticket_change", ticket.pk)

        actions = [
            (action, label)
            for action, label in ReviewForm.base_fields["action"].choices
            if ticket.status == services.REVIEW_ACTIONS[action][0]
            and actor.has_perm("tickets." + services.REVIEW_ACTIONS[action][2])
        ]
        response = TemplateResponse(
            request,
            "admin/tickets/review.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Support ticket"),
                "ticket": ticket,
                "events": ticket.events.order_by("revision"),
                "actions": actions,
                "show_image": ticket.has_attachment
                and actor.has_perm("tickets.view_ticket_attachment"),
                "error": api_message(error.code) if error else None,
            },
            status=error.status if error else 200,
        )
        response["Cache-Control"] = "private, no-store"
        return response

    @method_decorator(require_safe)
    def attachment(self, request, ticket_id):
        rows = support_tickets(request.user, "view_ticket_attachment")
        try:
            return media.image_response(attachment_for(rows, ticket_id))
        except AccountError as error:
            response = TemplateResponse(
                request,
                "admin/tickets/unavailable.html",
                {**self.admin_site.each_context(request), "title": api_message(error.code)},
                status=error.status,
            )
            response["Cache-Control"] = "private, no-store"
            return response
