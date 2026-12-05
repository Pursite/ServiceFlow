from django.urls import path

from . import api, notices
from .conversation_api import Messages

app_name = "tickets"
urlpatterns = [
    path("", api.TicketCreate.as_view(), name="create"),
    path("me/unread/", notices.Unread.as_view(), name="unread"),
    path("<uuid:ticket_id>/acknowledge/", notices.Acknowledge.as_view(), name="acknowledge"),
    path("me/", api.TicketList.as_view(), name="list"),
    path("<uuid:ticket_id>/", api.TicketDetail.as_view(), name="detail"),
    path("<uuid:ticket_id>/messages/", Messages.as_view(), name="messages"),
    path("<uuid:ticket_id>/attachment/", api.TicketImage.as_view(), name="attachment"),
]
