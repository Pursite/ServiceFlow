from django.urls import path

from . import api
from .conversation_api import Messages

app_name = "tickets"
urlpatterns = [
    path("", api.TicketCreate.as_view(), name="create"),
    path("me/", api.TicketList.as_view(), name="list"),
    path("<uuid:ticket_id>/", api.TicketDetail.as_view(), name="detail"),
    path("<uuid:ticket_id>/messages/", Messages.as_view(), name="messages"),
    path("<uuid:ticket_id>/attachment/", api.TicketImage.as_view(), name="attachment"),
]
