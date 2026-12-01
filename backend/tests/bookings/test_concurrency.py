from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from apps.accounts.models import OwnerIdentity, User
from apps.bookings import api, payments_boundary, services
from apps.bookings.models import Booking, BookingEvent, BookingNoticeIntent, State
from apps.catalog.models import BusinessCategory, Service, StaffService
from apps.locations.models import City, Country, Region
from apps.scheduling.models import SchedulingPolicy, WeeklyInterval
from apps.tenants.models import (
    BusinessLocation,
    Membership,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
    TenantLegalDetails,
)
from django.contrib.sessions.models import Session
from django.db import connection, connections, transaction
from tests.tenants.test_tenants_postgresql import public_session

from .test_bookings import FIRST, NOW, at, hold, mature_user, post, workspace


@pytest.fixture
def committed(django_db_setup, django_db_blocker, monkeypatch, settings):
    settings.BOOKINGS_PREVIEW_HOLDS = True
    monkeypatch.setattr(api, "require_budget_for", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)
    clock = [NOW]
    monkeypatch.setattr(services, "now_db", lambda: clock[0])
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        country_existed = Country.objects.filter(code="IR").exists()
        provider = mature_user()
        customers = [mature_user(), mature_user()]
        people = [provider.pk, *(person.pk for person in customers)]
        studios = [workspace(provider), workspace(provider)]
        browsers = [public_session(person) for person in customers]
        tenants = [studio[0].pk for studio in studios]
        sessions = [browser.session.session_key for browser in browsers] + [
            studio[2].session.session_key for studio in studios
        ]
        cities = [studio[0].location.city_id for studio in studios]
        regions = [studio[0].location.region_id for studio in studios]
        categories = [studio[0].category_id for studio in studios]
        try:
            yield clock, studios, browsers
        finally:
            with transaction.atomic():
                rows = Booking.objects.filter(tenant_id__in=tenants)
                BookingNoticeIntent.objects.filter(event__booking__in=rows).delete()
                BookingEvent.objects.filter(booking__in=rows).delete()
                for booking in rows:
                    booking.changes.all().delete()
                    booking.occupancy.all().delete()
                    booking.items.all().delete()
                rows.delete()
                WeeklyInterval.objects.filter(
                    policy__staff_profile__membership__tenant_id__in=tenants
                ).delete()
                SchedulingPolicy.objects.filter(
                    staff_profile__membership__tenant_id__in=tenants
                ).delete()
                StaffService.objects.filter(tenant_id__in=tenants).delete()
                Service.objects.filter(tenant_id__in=tenants).delete()
                TenantAuditEvent.objects.filter(tenant_id__in=tenants).delete()
                StaffProfile.objects.filter(membership__tenant_id__in=tenants).delete()
                Membership.objects.filter(tenant_id__in=tenants).delete()
                BusinessLocation.objects.filter(tenant_id__in=tenants).delete()
                TenantLegalDetails.objects.filter(tenant_id__in=tenants).delete()
                Tenant.objects.filter(pk__in=tenants).delete()
                City.objects.filter(pk__in=cities).delete()
                Region.objects.filter(pk__in=regions).delete()
                if not country_existed and not Region.objects.filter(country__code="IR").exists():
                    Country.objects.filter(code="IR").delete()
                BusinessCategory.objects.filter(pk__in=categories).delete()
                Session.objects.filter(pk__in=sessions).delete()
                OwnerIdentity.objects.filter(user_id__in=people).delete()
                User.objects.filter(pk__in=people).delete()


def offering(studio):
    return [{"id": studio[3]["id"], "configuration_revision": studio[3]["configuration_revision"]}]


@pytest.mark.postgresql
def test_simultaneous_cross_tenant_holds_for_global_provider_only_allow_one(committed):
    _, studios, browsers = committed

    def attempt(index):
        return post(
            browsers[index],
            studios[index][-1],
            {
                "starts_at": at(FIRST),
                "offerings": offering(studios[index]),
            },
        ).status_code

    barrier = Barrier(2, timeout=5)

    def synchronized(index):
        try:
            barrier.wait()
            return attempt(index)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(synchronized, range(2))) == [201, 409]


@pytest.mark.postgresql
def test_late_receipt_observes_clock_after_wait_and_has_one_disposition(committed, monkeypatch):
    clock, studios, browsers = committed
    row = hold(browsers[0], studios[0][-1], offering(studios[0]))
    receipt = payments_boundary.VerifiedDeposit(
        uuid4(), row.pk, 2, "TOMAN", row.total_tomans, row.deposit_policy
    )
    monkeypatch.setattr(payments_boundary, "resolve_verified_deposit", lambda _: receipt)
    waiting = Event()
    lock = services._lock_bookings

    def mark_wait(*args, **kwargs):
        waiting.set()
        return lock(*args, **kwargs)

    monkeypatch.setattr(services, "_lock_bookings", mark_wait)

    def pay():
        try:
            return payments_boundary.confirm_verified_deposit(row.pk, receipt.reference)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Booking.objects.select_for_update().get(pk=row.pk)
            job = pool.submit(pay)
            assert waiting.wait(timeout=3)
            clock[0] = row.hold_expires_at
        result = job.result(timeout=10)
    assert result.kind == "confirmation_reconciliation_required"
    assert Booking.objects.get(pk=row.pk).state == State.EXPIRED
    assert BookingEvent.objects.filter(receipt_reference=receipt.reference).count() == 1
