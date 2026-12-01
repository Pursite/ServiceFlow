from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.scheduling import rate_limits
from apps.scheduling.models import SchedulingPolicy, WeeklyInterval
from apps.tenants.models import Membership, Role, StaffProfile, Tenant, TenantAuditEvent
from django.contrib.sessions.models import Session
from django.db import connection, connections, transaction
from tests.tenants.test_tenants_postgresql import account, public_session, write


@pytest.mark.postgresql
@pytest.mark.parametrize("operation", ["competing_edit", "disable_provider"])
def test_first_writer_serializes_with_edit_and_eligibility(
    django_db_setup, django_db_blocker, monkeypatch, operation
):
    monkeypatch.setattr(rate_limits, "require_budget", lambda *_: None)
    barrier = Barrier(2, timeout=8)
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        owner = account()
        tenant = Tenant.objects.create(name=f"Scheduling race {uuid4().hex}")
        member = Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
        profile = StaffProfile.objects.create(membership=member, is_provider_enabled=True)
        clients = [public_session(owner), public_session(owner)]
        sessions = [browser.session.session_key for browser in clients]

        def perform(index):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '8s'")
                    cursor.execute("SET statement_timeout = '10s'")
                barrier.wait()
                if index == 1 and operation == "disable_provider":
                    return write(
                        clients[index],
                        "put",
                        f"{tenant.pk}/members/{member.pk}/provider-eligibility/",
                        {"enabled": False},
                    ).status_code
                body = {
                    "intervals": [
                        {"weekday": index, "kind": "WORK", "start": "09:00", "end": "24:00"}
                    ]
                }
                return write(
                    clients[index], "put", f"{tenant.pk}/scheduling/me/weekly/", body, etag='"0"'
                ).status_code
            finally:
                connections.close_all()

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                workers = [pool.submit(perform, index) for index in range(2)]
                results = [worker.result(timeout=20) for worker in workers]
            assert sorted(results) == ([200, 412] if operation == "competing_edit" else [200, 200])
            assert SchedulingPolicy.objects.get(pk=profile.pk).revision == 1
            assert WeeklyInterval.objects.filter(policy_id=profile.pk).count() == 1
            profile.refresh_from_db()
            assert profile.is_provider_enabled == (operation == "competing_edit")
            assert (
                TenantAuditEvent.objects.filter(
                    tenant=tenant, event_type="scheduling_configuration_changed"
                ).count()
                == 1
            )
        finally:
            with transaction.atomic():
                Session.objects.filter(pk__in=sessions).delete()
                TenantAuditEvent.objects.filter(tenant=tenant).delete()
                WeeklyInterval.objects.filter(policy_id=profile.pk).delete()
                SchedulingPolicy.objects.filter(pk=profile.pk).delete()
                StaffProfile.objects.filter(pk=profile.pk).delete()
                Membership.objects.filter(pk=member.pk).delete()
                Tenant.objects.filter(pk=tenant.pk).delete()
                User.objects.filter(pk=owner.pk).delete()
