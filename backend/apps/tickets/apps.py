from django.apps import AppConfig
from django.conf import settings
from django.core.checks import Tags, Warning, register


class TicketsConfig(AppConfig):
    name = "apps.tickets"

    def ready(self):
        register(Tags.security, deploy=True)(deployment_checks)


def deployment_checks(app_configs, **kwargs):
    from .storage import TicketStorage, private_root

    issues = []
    try:
        location = settings.STORAGES["ticket_media"]["OPTIONS"]["location"]
        private_root(location)
        if settings.PRODUCTION:
            with TicketStorage(location).directory():
                pass
    except OSError:
        issues.append(Warning("Configure a separate private Ticket media root.", id="tickets.W001"))
    if not settings.TICKETS_FINGERPRINT_KEYS:
        issues.append(Warning("Configure the Ticket fingerprint keyring.", id="tickets.W002"))
    return issues
