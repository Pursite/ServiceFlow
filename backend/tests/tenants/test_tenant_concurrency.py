from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from apps.accounts.models import User
from apps.accounts.security.redemption import lock_phone_ownership
from apps.catalog.models import BusinessCategory
from apps.locations.models import Region
from apps.tenants.models import (
    BusinessLocation,
    Invitation,
    InvitationStatus,
    Membership,
    Role,
    StaffProfile,
    Tenant,
    TenantAuditEvent,
    TenantLegalDetails,
    TenantStatus,
)
from apps.tenants.services import save_workspace
from django.contrib.sessions.models import Session
from django.db import connection, connections, transaction
from django.utils import timezone

from .iran_fixtures import add_ready_address
from .test_tenants_postgresql import accept, account, public_session, write


# The connection fixture intentionally commits only this test's own rows.
@pytest.mark.postgresql
@pytest.mark.parametrize("competing_action", ["accept", "revoke", "withdraw"])
def test_acceptance_serializes_with_other_terminal_actions(
    settings, django_db_setup, django_db_blocker, competing_action
):
    settings.PHONE_OWNERSHIP_HMAC_KEY = b"T" * 32
    phone = {"accept": "+989120008171", "revoke": "+989120008172", "withdraw": "+989120008173"}[
        competing_action
    ]
    barrier = Barrier(2, timeout=8)
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"] == "serviceflow_test"
        with transaction.atomic():
            owner, recipient = account(), account(phone)
            category = BusinessCategory.objects.create(
                slug=f"race-{uuid4().hex}", name="Race test category"
            )
            tenant = Tenant.objects.create(
                name="Invitation race test",
                category=category,
                description="Temporary integration fixture",
                contact_phone="+989120000178",
                mode="TEAM",
                registration_completed_at=timezone.now(),
                status=TenantStatus.APPROVED,
            )
            owner_member = Membership.objects.create(tenant=tenant, user=owner, role=Role.OWNER)
            StaffProfile.objects.create(membership=owner_member)
            country, region, city = add_ready_address(tenant)
            digest = lock_phone_ownership(phone)[phone]
            invitation = Invitation.objects.create(
                tenant=tenant,
                inviter=owner_member,
                requested_role=Role.EMPLOYEE,
                destination_phone=phone,
                destination_digest=digest,
                issued_phone_revision=0,
                bound_recipient=recipient,
                expires_at=timezone.now() + timedelta(days=1),
            )
        owner_browser = public_session(owner)
        recipient_browsers = [public_session(recipient), public_session(recipient)]
        session_ids = [
            client.session.session_key for client in [owner_browser, *recipient_browsers]
        ]

        def perform(action, browser):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '8s'")
                    cursor.execute("SET statement_timeout = '10s'")
                barrier.wait()
                if action == "accept":
                    return accept(browser, invitation.pk).status_code
                if action == "withdraw":
                    with transaction.atomic():
                        actor = User.objects.select_for_update().get(pk=owner.pk)
                        locked = Tenant.objects.select_for_update().get(pk=tenant.pk)
                        locked.description = "Updated public description"
                        save_workspace(locked, actor, "profile_changed", public=True)
                    return 200
                return write(
                    browser, "post", f"{tenant.pk}/invitations/{invitation.pk}/revoke/"
                ).status_code
            finally:
                connections.close_all()

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                accepting = executor.submit(perform, "accept", recipient_browsers[0])
                other = executor.submit(
                    perform,
                    competing_action,
                    owner_browser if competing_action == "revoke" else recipient_browsers[1],
                )
                statuses = sorted([accepting.result(timeout=20), other.result(timeout=20)])
            invitation.refresh_from_db()
            if competing_action == "accept":
                assert statuses == [200, 200]
                assert invitation.status == InvitationStatus.ACCEPTED
            elif competing_action == "revoke":
                assert statuses == [200, 409]
                assert invitation.status in (InvitationStatus.ACCEPTED, InvitationStatus.REVOKED)
            else:
                tenant.refresh_from_db()
                assert tenant.status == TenantStatus.DRAFT
                assert statuses == (
                    [200, 200] if invitation.status == InvitationStatus.ACCEPTED else [200, 404]
                )
                assert invitation.status in (InvitationStatus.PENDING, InvitationStatus.ACCEPTED)
            assert Membership.objects.filter(tenant=tenant, user=recipient).count() == int(
                invitation.status == InvitationStatus.ACCEPTED
            )
        finally:
            with transaction.atomic():
                Session.objects.filter(pk__in=session_ids).delete()
                TenantAuditEvent.objects.filter(tenant=tenant).delete()
                Invitation.objects.filter(pk=invitation.pk).delete()
                BusinessLocation.objects.filter(tenant=tenant).delete()
                TenantLegalDetails.objects.filter(tenant=tenant).delete()
                city.delete()
                region.delete()
                if not Region.objects.filter(country=country).exists():
                    country.delete()
                StaffProfile.objects.filter(membership__tenant=tenant).delete()
                Membership.objects.filter(tenant=tenant).exclude(role=Role.OWNER).delete()
                User.objects.filter(pk=recipient.pk).delete()
                Tenant.objects.filter(pk=tenant.pk).update(
                    status=TenantStatus.ARCHIVED, category=None, registration_completed_at=None
                )
                category.delete()
