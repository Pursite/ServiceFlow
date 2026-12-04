import pytest


@pytest.fixture
def ticket_media(settings, tmp_path):
    root = tmp_path / "private-tickets"
    settings.STORAGES = {
        **settings.STORAGES,
        "ticket_media": {
            "BACKEND": "apps.tickets.storage.TicketStorage",
            "OPTIONS": {"location": str(root)},
        },
    }
    return root


@pytest.fixture
def ticket_budgets(monkeypatch):
    monkeypatch.setattr("apps.tickets.api.budget", lambda *_args: None)
    monkeypatch.setattr("apps.tickets.conversation_api.services_budget", lambda *_args: None)
    monkeypatch.setattr("apps.reports.api.consume", lambda *_args, **_kwargs: None)
