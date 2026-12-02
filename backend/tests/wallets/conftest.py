from datetime import timedelta

import pytest
from apps.bookings import api as bookings_api
from apps.bookings import services as bookings
from apps.wallets import api
from apps.wallets.policy import now_db


@pytest.fixture
def wallet_clock(monkeypatch, settings, django_db_setup, django_db_blocker):
    settings.BOOKINGS_PREVIEW_HOLDS = True
    monkeypatch.setattr(bookings_api, "require_budget_for", lambda *_a, **_kw: None)
    monkeypatch.setattr(api, "require_budget_for", lambda *_a, **_kw: None)
    monkeypatch.setattr("apps.scheduling.rate_limits.require_budget", lambda *_a: None)
    with django_db_blocker.unblock():
        current = now_db().replace(hour=4, minute=0, second=0, microsecond=0)
    stamp = [current - timedelta(days=4)]
    monkeypatch.setattr(bookings, "now_db", lambda: stamp[0])
    return stamp
